"""Exercise an explicitly selected disposable demo project with fixture diagnosis."""
import argparse
import json
import subprocess
import time
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project", help="Name of a running, disposable Compose project")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    def compose(*values: str) -> str:
        result = subprocess.run(["docker", "compose", "-p", args.project, *values],
                                check=True, capture_output=True, text=True, timeout=45)
        return result.stdout.strip()

    def snapshot():
        code = """import json
from detective.store import Store
store=Store()
print(json.dumps({
    "model":store.metadata("model"),
    "incidents":[dict(row) for row in store.query("SELECT * FROM incidents ORDER BY anchor")],
    "decisions":[dict(row) for row in store.query("SELECT * FROM decisions ORDER BY end_at DESC LIMIT 30")],
}))
"""
        return json.loads(compose("exec", "-T", "worker", "python", "-c", code))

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
            for mode, cause in (("schema", "schema_mismatch"), ("stall", "source_stall")):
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
                after = [json.loads(row["window_json"]) for row in current["decisions"]
                         if observed["anchor"] - 2 * window <= row["end_at"] <= observed["confirmed"]]
                onset = min(row["observed_at"] for row in after
                            if (row["failures"] > 0 if mode == "schema" else not row["producer_healthy"]))
                delay = 1 + (observed["confirmed"] - onset) // window
                assert delay <= 3
                previous_ids.add(observed["id"])
                if attempt == 1 and mode == "schema":
                    compose("restart", "worker")
                # Two more faulty windows must deduplicate even across restart.
                wait_for(lambda state: state["decisions"][0]["end_at"] >= observed["confirmed"] + 2 * window,
                         "additional fault windows")
                fault("healthy")
                wait_for(healthy, "observed recovery")
                latest = snapshot()
                assert {row["id"] for row in latest["incidents"]} == previous_ids
                restored = next(row for row in latest["incidents"] if row["id"] == observed["id"])
                results.append(dict(rehearsal=attempt, scenario=mode, incident=observed["id"], cause=cause,
                                    confidence=outcome["confidence"], completed_windows_to_alert=delay,
                                    investigation_seconds=outcome["duration_seconds"], tool_calls=observed["calls"],
                                    input_tokens=observed["tokens_input"], output_tokens=observed["tokens_output"],
                                    evidence_ids=outcome["evidence_ids"], recovered_at=restored["recovered"]))
    finally:
        fault("healthy")
    output = json.dumps(dict(model="fixture", window_seconds=window, rehearsals=results), indent=2) + "\n"
    if args.output:
        args.output.write_text(output)
    print(output, end="")


if __name__ == "__main__":
    main()
