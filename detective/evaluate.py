"""Reproducible held-out detector and investigator evaluation."""
import argparse
import asyncio
import json
import os
import tempfile
from pathlib import Path

from detective.config import DATASET, JOB, PIPELINE, SOURCE, UPSTREAM, cadence
from detective.detection import fit, freshness_scores, metrics, score_runs, traces
from detective.grounding import SCHEMA_CAUSE, STALL_CAUSE
from detective.investigation import FixtureProvider, OpenAIProvider, investigate
from detective.store import Store
from detective.workload import order_volume


def evidence_trace(seed: int, cause: str, window: int, missing: bool = False) -> tuple[dict, int]:
    anchor = (1_800_000_000 + seed * 60) // window * window
    schema_case = cause == SCHEMA_CAUSE
    earlier = order_volume(seed, 0, window)
    continued = order_volume(seed, 1, window) if schema_case else 0
    run_time = anchor - seed % window
    version = seed % 13 + 2
    rows = {
        "get_lineage": [dict(evidence_id="lineage:orders", dataset_id=DATASET, pipeline_id=PIPELINE,
                             upstream_dataset=UPSTREAM, job_id=JOB, source_id=SOURCE)],
        "get_job_runs": [dict(evidence_id=f"run:{run_time}", observed_at=run_time, started_at=run_time,
                              job_id=JOB, dataset_id=DATASET, upstream_dataset=UPSTREAM,
                              status="failed" if schema_case else "waiting", input_count=continued,
                              schema_version=version if schema_case else 1,
                              error_code="missing_field" if schema_case else None,
                              missing_field="amount_cents" if schema_case else None,
                              error_summary="Aggregation could not read amount_cents" if schema_case else None)],
        "get_schema_changes": [dict(evidence_id=f"schema:{version}", observed_at=run_time - 1,
                                    dataset_id=UPSTREAM, version=version, amount_field="total_cents",
                                    field_type="integer")] if not missing and schema_case else [],
        "get_metric_windows": [dict(evidence_id=f"window:{anchor}", observed_at=anchor, pipeline_id=PIPELINE,
                                    window_start=anchor - window, orders=continued, failures=int(schema_case),
                                    freshness=window, complete=True, producer_healthy=schema_case,
                                    telemetry_at=anchor, last_publish=anchor - window, source_id=SOURCE)],
        "get_source_health": [
            dict(evidence_id=f"source:{anchor - window}", observed_at=anchor - window, source_id=SOURCE,
                 producer_at=anchor - window, orders=earlier, heartbeat_expired=False),
            dict(evidence_id=f"source:{anchor}", observed_at=anchor, source_id=SOURCE,
                 producer_at=anchor if schema_case else anchor - window,
                 orders=continued, heartbeat_expired=not schema_case),
        ] if not missing else [],
    }
    return rows, anchor


async def diagnosis_case(seed, expected, window, agent, missing=False):
    rows, anchor = evidence_trace(seed, expected, window, missing)

    async def reader(name, params):
        return [row for row in rows[name] if len(params) == 1 or params[1] <= row["observed_at"] <= params[2]]

    with tempfile.TemporaryDirectory() as tmp:
        store = Store(Path(tmp) / "incidents.sqlite3")
        store.initialize()
        store.execute("INSERT INTO incidents (id,pipeline,anomaly_type,dataset,anchor,confirmed,opened) VALUES (?,?,?,?,?,?,?)",
                      ("fixture-incident", PIPELINE, "window_outlier", DATASET, anchor, anchor + window, anchor + window))
        for metric in rows["get_metric_windows"]:
            store.execute("INSERT INTO decisions VALUES (?,?,?,?,?,?)",
                          (anchor, json.dumps(metric), 0.8, 0.6, True, False))
        incident = store.query("SELECT * FROM incidents")[0]
        result = await investigate(store, incident, window, agent, reader)
        end = store.query("SELECT * FROM incidents")[0]
        return dict(seed=seed, expected=expected, cause=result["cause"], confidence=result["confidence"],
                    correct=result["cause"] == expected and result["confidence"] == "High",
                    evidence_ids=result["evidence_ids"], missing=result["missing"],
                    seconds=result["duration_seconds"], calls=end["calls"],
                    input_tokens=end["tokens_input"], output_tokens=end["tokens_output"])


async def diagnose(window, use_model):
    model = os.getenv("OPENAI_MODEL", "gpt-4.1-mini") if use_model else "fixture"
    key = os.getenv("OPENAI_API_KEY", "")
    if use_model and not key:
        raise SystemExit("OPENAI_API_KEY is required for the model-backed evaluation.")
    def agent():
        return OpenAIProvider(model, key) if use_model else FixtureProvider()
    checks = [await diagnosis_case(seed, cause, window, agent(), missing=missing)
              for cause in (SCHEMA_CAUSE, STALL_CAUSE)
              for seed, missing in [(seed, False) for seed in range(3000, 3005)] + [(3010, True)]]
    summary = {cause: sum(row["correct"] for row in checks if row["expected"] == cause)
               for cause in (SCHEMA_CAUSE, STALL_CAUSE)}
    return dict(model=model, scored_traces_per_cause=5, correct_high_confidence=summary,
                missing_evidence_traces=2, traces=checks)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-backed", action="store_true", help="Send synthetic evidence to the configured OpenAI model.")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    window, job = cadence()
    detector = fit(window, job)
    held_out = traces(2000, 10, window, job)
    config = detector.metadata
    report = {
        "configuration": config,
        "evaluation_seeds": [2000, 2009], "windows_per_run": 32,
        "isolation_forest_with_failure_guard": metrics(score_runs(held_out, detector.batch), config["threshold"]),
        "raw_isolation_forest": metrics(score_runs(held_out, detector.raw_batch), config["raw_threshold"]),
        "freshness_baseline": metrics(score_runs(held_out, freshness_scores), config["freshness_baseline_threshold"]),
        "investigation": asyncio.run(diagnose(window, args.model_backed)),
    }
    rendered = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.write_text(rendered)
    else:
        print(rendered, end="")


if __name__ == "__main__":
    main()
