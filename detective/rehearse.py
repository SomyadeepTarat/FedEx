"""Exercise an explicitly selected disposable demo project with fixture diagnosis."""
import argparse
import json
import subprocess
import time
from pathlib import Path

from detective.reporting import write_examples


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", help="Name of a running, disposable Compose project")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--artifacts", type=Path, help="Write approval packages and investigation audit traces")
    args = parser.parse_args()

    def compose(*values: str) -> str:
        result = subprocess.run(["docker", "compose", "-p", args.project, *values],
                                check=True, capture_output=True, text=True, timeout=45)
        return result.stdout.strip()

    def snapshot():
        code = """import json
from detective.store import Store
store=Store()
incidents=[dict(row) for row in store.query("SELECT * FROM incidents ORDER BY anchor")]
print(json.dumps({
    "model":store.metadata("model"),
    "incidents":incidents,
    "packages":{row["id"]:store.approval_package(row["id"]) for row in incidents},
    "decisions":[dict(row) for row in store.query("SELECT * FROM decisions ORDER BY end_at DESC LIMIT 30")],
}))
"""
        return json.loads(compose("exec", "-T", "worker", "python", "-c", code))

    def trace(incident_id):
        code = """import json, sys
from detective.reporting import incident_trace
from detective.store import Store
store = Store()
row = store.query("SELECT * FROM incidents WHERE id=?", (sys.argv[1],))[0]
print(json.dumps(incident_trace(store, row)))
"""
        return json.loads(compose("exec", "-T", "worker", "python", "-c", code, incident_id))

    def wait_for(predicate, description, timeout=45):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            state = snapshot()
            if result := predicate(state):
                return result
            time.sleep(0.75)
        raise RuntimeError(f"Timed out waiting for {description}")

    def fault(mode):
        compose("exec", "-T", "simulator", "python", "-m", "detective.simulator", mode)

    def healthy(state):
        decisions = state["decisions"]
        return len(decisions) >= 2 and all(row["healthy"] for row in decisions[:2]) and all(
            incident["recovered"] for incident in state["incidents"]
        )

    mode = compose("exec", "-T", "worker", "printenv", "INVESTIGATOR_MODE")
    if mode != "fixture":
        raise SystemExit("Start the disposable project in fixture mode before rehearsal.")
    if args.repeat < 1:
        parser.error("--repeat must be positive")
    results = []
    try:
        fault("healthy")
        wait_for(healthy, "two healthy baseline windows")
        baseline = snapshot()
        window = baseline["model"]["window_seconds"]
        if window != 5:
            raise SystemExit("Rehearsal uses the five-second demo cadence.")
        previous_ids = {row["id"] for row in baseline["incidents"]}
        for attempt in range(1, args.repeat + 1):
            for mode, cause in (("schema", "schema_mismatch"), ("stall", "source_stall"),
                                ("quality", "invalid_order_amounts")):
                print(f"Rehearsal {attempt}, triggering {mode}", flush=True)
                fault(mode)

                def new_incident(state):
                    fresh = [row for row in state["incidents"] if row["id"] not in previous_ids]
                    if fresh and fresh[0]["status"] != "Investigating":
                        return fresh[0]

                observed = wait_for(new_incident, f"{mode} diagnosis")
                current = snapshot()
                outcome = json.loads(observed["result"])
                assert observed["status"] == "Diagnosed" and outcome["cause"] == cause, outcome
                assert outcome["confidence"] == "High" and outcome["evidence_ids"], outcome
                package = current["packages"][observed["id"]]
                assert package["approval_status"] == "Awaiting human approval" and package["review"] is None
                assert not package["changes_applied"]
                assert package["diagnosis"]["evidence_ids"] == outcome["evidence_ids"]
                assert all(package[key] for key in ("impact", "risks", "validation", "rollback_trigger", "rollback"))
                after = [json.loads(row["window_json"]) for row in current["decisions"]
                         if observed["anchor"] - 2 * window <= row["end_at"] <= observed["confirmed"]]
                onset = min(row["observed_at"] for row in after
                            if (not row["producer_healthy"] if mode == "stall" else row["failures"] > 0))
                delay = 1 + (observed["confirmed"] - onset) // window
                assert delay <= 3
                previous_ids.add(observed["id"])
                if attempt == 1 and mode == "schema":
                    compose("restart", "worker")
                # Two more faulty windows must deduplicate even across restart.
                pending = wait_for(
                    lambda state: state if state["decisions"][0]["end_at"] >= observed["confirmed"] + 2 * window else None,
                    "additional fault windows",
                )
                assert pending["packages"][observed["id"]] == package
                fault_window = json.loads(pending["decisions"][0]["window_json"])
                assert fault_window["freshness"] >= 2 * window
                fault("healthy")
                wait_for(healthy, "observed recovery")
                latest = snapshot()
                assert {row["id"] for row in latest["incidents"]} == previous_ids
                restored = next(row for row in latest["incidents"] if row["id"] == observed["id"])
                closed = latest["packages"][observed["id"]]
                assert closed["approval_status"] == "Closed after recovery" and closed["review"] is None
                if args.artifacts and attempt == 1:
                    write_examples(args.artifacts, mode, package, trace(observed["id"]))
                results.append(dict(rehearsal=attempt, scenario=mode, incident=observed["id"], cause=cause,
                                    confidence=outcome["confidence"], completed_windows_to_alert=delay,
                                    investigation_seconds=outcome["duration_seconds"], tool_calls=observed["calls"],
                                    input_tokens=observed["tokens_input"], output_tokens=observed["tokens_output"],
                                    evidence_ids=outcome["evidence_ids"], recovered_at=restored["recovered"],
                                    approval_package=package, gate_at_detection=package["approval_status"],
                                    freshness_while_waiting_seconds=fault_window["freshness"],
                                    gate_after_presenter_reset=closed["approval_status"],
                                    changes_applied=closed["changes_applied"]))
    finally:
        fault("healthy")
    output = json.dumps(dict(model="fixture", window_seconds=window, rehearsals=results), indent=2) + "\n"
    if args.output:
        args.output.write_text(output)
    print(output, end="")


if __name__ == "__main__":
    main()
