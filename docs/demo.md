# Live judge walkthrough

## Start the demo

From the repository root, start a dedicated local Compose project. Fixture mode uses live telemetry and the same evidence checks as the model-backed workflow. It runs without a provider key.

```sh
INVESTIGATOR_MODE=fixture docker compose -p pipeline-detective-final up -d --build
```

Open [the dashboard](http://127.0.0.1:8501) and wait for a fresh publication and two healthy windows. Use a separate presenter terminal for simulator commands.

## 1. Detect and diagnose the schema rename

```sh
docker compose -p pipeline-detective-final exec simulator python -m detective.simulator schema
```

Open the single alert. Show the anomaly score, the first flagged window, and the failed job run. Follow the schema citation to see `total_cents` in the matching version, then show that orders kept arriving.

## 2. Review the schema recommendation

Open **Remediation approval** and show **Awaiting human approval**. The analyst can download the exact proposal and its cited telemetry. Walk through the currency-unit risk, the risk of duplicate revenue during replay, and the validation and rollback criteria. Wait for another completed window and point out the increasing freshness delay while the package is pending.

A judge can approve, reject, or send the package back with a reviewer name and rationale. A send-back records the revision request and closes that version. Give the next completed window time to arrive and verify that the fault is still present. The demo stops the agent at the human gate and applies no remediation.

## 3. Demonstrate the same symptom from a source stall

Reset the simulator from the presenter terminal and wait for **Recovered**. This is a separate demo control. If the previous package had no review, it now reads **Closed after recovery**.

```sh
docker compose -p pipeline-detective-final exec simulator python -m detective.simulator healthy
```

Trigger the second fault.

```sh
docker compose -p pipeline-detective-final exec simulator python -m detective.simulator stall
```

Show the same stale dataset. This time cite the waiting run, expired heartbeat and falling order counts. Open the new approval package and compare the proposed checkpoint verification, backlog risks and conditions for pausing delivery. Leave the gate pending.

## 4. Show another failure class

Reset separately and wait for recovery. Run the data-quality case. Show the failed run, the matching quality-check count, and the different validation and rollback steps. This scenario uses the same detector and approval workflow.

```sh
docker compose -p pipeline-detective-final exec simulator python -m detective.simulator quality
```

## 5. Show the safety boundary

- Run the runtime permission tests. The worker can read curated telemetry and PostgreSQL rejects platform writes.
- For a missing-evidence demonstration, reset separately, wait for recovery, and trigger `missing` instead of `stall`. The app shows the open schema check and blocks review.
- The optional [offline schema replay](../README.md#verify) runs on synthetic fixtures. It demonstrates a field mapping check independently of the live simulator.

```sh
docker compose -p pipeline-detective-final exec -T -e RUN_PG_TESTS=1 worker python -m pytest -q
```

See the [measured detector results](results.md), [final rehearsal](final-rehearsal.json), and [approval packages and audit traces](examples/README.md).

## Submission checklist

- Provide the reviewed repository, [design brief](design.pdf), judge walkthrough, [examples](examples/README.md) and [usage declaration](usage.md).
- Verify repository and presentation links with judge-equivalent access after publication.
- Run model-backed evidence evaluation with the selected provider and model before claiming model accuracy.
