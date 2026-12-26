import asyncio
from concurrent.futures import ThreadPoolExecutor

import pytest

from detective.config import DATASET, PIPELINE
from detective.evaluate import evidence_trace
from detective.grounding import SCHEMA_CAUSE, STALL_CAUSE
from detective.investigation import FixtureProvider, OpenAIProvider, investigate
from detective.store import SCHEMA, Store


def finish_incident(tmp_path, cause=SCHEMA_CAUSE, *, missing=False, agent=None):
    store = Store(tmp_path / "incidents.sqlite3")
    store.initialize()
    records, anchor = evidence_trace(3002, cause, 5, missing)
    store.execute(
        """INSERT INTO incidents (id,pipeline,anomaly_type,dataset,anchor,confirmed,opened)
           VALUES ('test',?,'window_outlier',?,?,?,?)""",
        (PIPELINE, DATASET, anchor, anchor + 5, anchor + 5),
    )

    async def reader(name, params):
        return records[name]

    incident = store.query("SELECT * FROM incidents")[0]
    result = asyncio.run(investigate(store, incident, 5, agent or FixtureProvider(), reader))
    return store, result


@pytest.mark.parametrize(("cause", "keyword"), [(SCHEMA_CAUSE, "total_cents"), (STALL_CAUSE, "checkpoint")])
def test_verified_incident_prepares_portable_package_and_stops(tmp_path, cause, keyword):
    store, result = finish_incident(tmp_path, cause)
    package = Store(store.path).approval_package("test")
    assert result["confidence"] == "High"
    assert package["approval_status"] == "Awaiting human approval"
    assert package["review"] is None and package["changes_applied"] is False
    assert keyword in package["change"]
    assert package["diagnosis"]["evidence_ids"] == [row["evidence_id"] for row in package["evidence"]]
    assert all(package[key] for key in ("dataset", "impact", "risks", "validation", "rollback_trigger", "rollback"))
    assert len(store.query("SELECT * FROM approval_packages")) == 1
    assert not store.query("SELECT * FROM approval_reviews")


@pytest.mark.parametrize("agent", [None, OpenAIProvider("unavailable", "")])
def test_missing_evidence_and_provider_outage_never_open_review(tmp_path, agent):
    store, result = finish_incident(tmp_path, missing=True, agent=agent)
    assert result["confidence"] in ("Medium", "Low")
    assert store.approval_package("test") is None
    assert not store.record_review("test", "approve", "Reviewer", "Decision", 10)


def test_recovery_closes_pending_review(tmp_path):
    store, _ = finish_incident(tmp_path)
    store.execute("UPDATE incidents SET recovered=105 WHERE id='test'")
    assert not store.record_review("test", "approve", "Reviewer", "Recovered already", 106)
    package = store.approval_package("test")
    assert package["approval_status"] == "Closed after recovery"
    assert package["review"] is None and package["changes_applied"] is False


@pytest.mark.parametrize(("decision", "state"), [("approve", "Approved"), ("reject", "Rejected"), ("send_back", "Sent back for revision")])
def test_review_persists_without_mutating_diagnosis_or_health(tmp_path, decision, state):
    store, _ = finish_incident(tmp_path)
    incident_before = dict(store.query("SELECT * FROM incidents")[0])
    with pytest.raises(ValueError):
        store.record_review("test", decision, " ", "Rationale", 10)
    assert store.record_review("test", decision, " Demo reviewer ", " Review rationale ", 11)
    assert not store.record_review("test", "approve", "Second reviewer", "Overwrite attempt", 12)
    assert dict(store.query("SELECT * FROM incidents")[0]) == incident_before
    package = Store(store.path).approval_package("test")
    assert package["approval_status"] == state
    assert package["review"] == dict(decision=decision, reviewer="Demo reviewer",
                                      rationale="Review rationale", reviewed_at=11)
    assert package["changes_applied"] is False
    assert len(store.query("SELECT * FROM timeline WHERE note LIKE 'Human review%'")) == 1


def test_concurrent_reviews_record_one_decision(tmp_path):
    store, _ = finish_incident(tmp_path)
    with ThreadPoolExecutor(max_workers=2) as pool:
        attempts = [
            pool.submit(store.record_review, "test", decision, decision, "Review rationale", index)
            for index, decision in enumerate(("approve", "reject"), start=1)
        ]
        assert sum(attempt.result() for attempt in attempts) == 1
    assert len(store.query("SELECT * FROM approval_reviews")) == 1


def test_existing_database_adds_tables_without_reopening_legacy_incidents(tmp_path):
    store = Store(tmp_path / "old.sqlite3")
    with store.connect() as conn:
        conn.executescript(SCHEMA.split("CREATE TABLE IF NOT EXISTS approval_packages")[0])
        conn.execute(
            """INSERT INTO incidents (id,pipeline,anomaly_type,dataset,anchor,confirmed,opened,status,result)
               VALUES ('legacy',?,'window_outlier',?,100,105,105,'Diagnosed','{}')""",
            (PIPELINE, DATASET),
        )
    store.initialize()
    assert store.approval_package("legacy") is None
    assert store.query("SELECT result FROM incidents WHERE id='legacy'")[0]["result"] == "{}"


def test_existing_reviews_survive_send_back_migration(tmp_path):
    store, _ = finish_incident(tmp_path)
    assert store.record_review("test", "approve", "Reviewer", "Original decision", 11)
    with store.connect() as conn:
        conn.execute("ALTER TABLE approval_reviews RENAME TO tmp_current")
        conn.execute(SCHEMA[SCHEMA.index("CREATE TABLE IF NOT EXISTS approval_reviews"):]
                     .replace("('approve', 'reject', 'send_back')", "('approve', 'reject')"))
        conn.execute("INSERT INTO approval_reviews SELECT * FROM tmp_current")
        conn.execute("DROP TABLE tmp_current")
    store.initialize()
    store.initialize()
    assert store.approval_package("test")["review"]["decision"] == "approve"
    assert "send_back" in store.query("SELECT sql FROM sqlite_master WHERE name='approval_reviews'")[0]["sql"]
