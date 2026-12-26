import asyncio
import json

import pytest

from detective.config import DATASET, PIPELINE, UPSTREAM
from detective.evaluate import evidence_trace
from detective.grounding import QUALITY_CAUSE, SCHEMA_CAUSE
from detective.investigation import FixtureProvider, investigate
from detective.reporting import approval_markdown, incident_trace
from detective.store import Store
from detective.triage import classify


@pytest.mark.parametrize(("signal", "severity"), [
    (dict(freshness=10, failures=0, last_publish=90), "High"),
    (dict(freshness=0, failures=1, last_publish=100), "Medium"),
    (dict(freshness=0, failures=0, last_publish=100), "Low"),
])
def test_severity_is_independent_of_diagnosis(signal, severity):
    observations = [{**signal, "observed_at": 100, "window_start": 95}]
    assert classify(observations)["severity"] == severity
    assert classify(observations, SCHEMA_CAUSE)["severity"] == severity


@pytest.mark.parametrize(("error", "matched_check", "expected_confidence"), [
    ("invalid_amounts", True, "High"),
    ("invalid_amounts", False, "Medium"),
    ("unseen_dependency_failure", False, "Low"),
])
def test_new_failure_class_and_unknown_error(tmp_path, error, matched_check, expected_confidence):
    store = Store(tmp_path / "incident.sqlite3")
    store.initialize()
    records, anchor = evidence_trace(3002, SCHEMA_CAUSE, 5)
    run = records["get_job_runs"][0]
    run.update(error_code=error, missing_field=None, error_summary="Aggregation failed")
    check_id = "quality:unseen"
    records["get_quality_checks"] = [dict(
        evidence_id=check_id, dataset_id=UPSTREAM, observed_at=run["observed_at"],
        run_id=run["evidence_id"] if matched_check else "other-run",
        check_code="nonnegative_amount_cents", invalid_count=1,
    )]
    store.execute(
        """INSERT INTO incidents (id,pipeline,anomaly_type,dataset,anchor,confirmed,opened)
           VALUES ('unseen',?,'window_outlier',?,?,?,?)""",
        (PIPELINE, DATASET, anchor, anchor + 5, anchor + 5),
    )
    metric = records["get_metric_windows"][0]
    store.execute("INSERT INTO decisions VALUES (?,?,?,?,?,?)", (anchor, json.dumps(metric), 1, 0.7, 1, 0))

    async def reader(name, params):
        return records[name]

    incident = store.query("SELECT * FROM incidents")[0]
    result = asyncio.run(investigate(store, incident, 5, FixtureProvider(), reader))
    assert result["confidence"] == expected_confidence
    trace = incident_trace(store, store.query("SELECT * FROM incidents")[0])
    assert trace["usage"]["tool_calls"] > 0
    assert run["evidence_id"] in trace["causal_chain"]["evidence_ids"]
    package = store.approval_package("unseen")
    if matched_check:
        assert result["cause"] == QUALITY_CAUSE
        assert result["triage"]["failure_domain"] == "Data quality"
        assert package["changes_applied"] is False
        assert "Rollback considerations" in approval_markdown(package)
        assert check_id in package["diagnosis"]["evidence_ids"]
    else:
        assert package is None and result["missing"]
        if error == "unseen_dependency_failure":
            assert result["cause"] == "unknown"
            assert trace["status"] == "Inconclusive"
