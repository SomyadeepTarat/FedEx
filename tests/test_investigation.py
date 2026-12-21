import asyncio

import pytest

from detective.config import DATASET, JOB
from detective.evaluate import diagnosis_case, evidence_trace
from detective.grounding import SCHEMA_CAUSE, STALL_CAUSE, verify_claim
from detective.investigation import FixtureProvider, TransientProviderError, investigate
from detective.store import Store
from detective.telemetry import Scope, validate_arguments


@pytest.mark.parametrize("cause", [SCHEMA_CAUSE, STALL_CAUSE])
def test_grounded_diagnosis_and_missing_evidence(cause):
    result = asyncio.run(diagnosis_case(3002, cause, 5, FixtureProvider()))
    assert result["correct"]
    assert result["evidence_ids"]
    assert result["calls"] <= 6
    partial = asyncio.run(diagnosis_case(3002, cause, 5, FixtureProvider(), missing=True))
    assert partial["confidence"] == "Medium"
    assert partial["missing"]


def test_wrong_entity_time_and_fabricated_citations():
    rows, anchor = evidence_trace(3002, SCHEMA_CAUSE, 5)
    scope = Scope(anchor, anchor + 5, 5)
    with pytest.raises(ValueError):
        validate_arguments("get_job_runs", dict(job_id="other", start=scope.start, end=scope.confirmed), scope)
    with pytest.raises(ValueError):
        validate_arguments("get_job_runs", dict(job_id=JOB, start=scope.start - 1, end=scope.confirmed), scope)
    with pytest.raises(ValueError):
        validate_arguments("get_job_runs", dict(job_id=JOB, start=str(scope.start), end=scope.confirmed), scope)
    row = rows["get_job_runs"][0]
    key = row["evidence_id"]
    base = dict(cause=SCHEMA_CAUSE, dataset=DATASET, component=JOB)
    with pytest.raises(ValueError):
        verify_claim({**base, "evidence_ids": ["imaginary"]}, {}, scope)
    with pytest.raises(ValueError):
        verify_claim({**base, "evidence_ids": [key]},
                     {key: {**row, "tool": "get_job_runs", "observed_at": scope.confirmed + 1}}, scope)


def test_schema_after_failure_cannot_assign_high():
    rows, anchor = evidence_trace(3002, SCHEMA_CAUSE, 5)
    records = {row["evidence_id"]: {**row, "tool": name} for name, values in rows.items() for row in values}
    schema_key = rows["get_schema_changes"][0]["evidence_id"]
    records[schema_key]["observed_at"] = anchor + 1
    result = verify_claim(dict(cause=SCHEMA_CAUSE, dataset=DATASET, component=JOB, evidence_ids=list(records)),
                          records, Scope(anchor, anchor + 5, 5))
    assert result["confidence"] == "Medium"


def test_stall_with_current_heartbeat_and_input_is_inconclusive():
    rows, anchor = evidence_trace(3002, STALL_CAUSE, 5)
    source = rows["get_source_health"][1]
    source.update(heartbeat_expired=False, orders=17, producer_at=anchor)
    records = {row["evidence_id"]: {**row, "tool": name} for name, values in rows.items() for row in values}
    result = verify_claim(dict(cause=STALL_CAUSE, dataset=DATASET, component="order_producer", evidence_ids=list(records)),
                          records, Scope(anchor, anchor + 5, 5))
    assert result["confidence"] == "Low"


def test_provider_outage_preserves_evidence(tmp_path):
    store = Store(tmp_path / "app.db")
    store.initialize()
    store.execute("""INSERT INTO incidents (id,pipeline,anomaly_type,dataset,anchor,confirmed,opened)
                     VALUES ('test','orders','window_outlier',?,100,105,105)""", (DATASET,))
    row = dict(evidence_id="lineage:orders", tool="get_lineage", dataset_id=DATASET, pipeline_id="orders")
    store.record_check("test", 106, "Earlier check", [row])

    class Offline:
        model = "outage"
        async def turn(self, *args):
            raise TransientProviderError("Provider unavailable")

    result = asyncio.run(investigate(store, store.query("SELECT * FROM incidents")[0], 5, Offline()))
    current = store.query("SELECT * FROM incidents")[0]
    assert current["status"] == "Inconclusive"
    assert current["provider_retries"] == 1
    assert store.evidence("test") == {"lineage:orders": row}
    assert result["missing"] == ["Provider unavailable"]
