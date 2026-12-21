# Judge walkthrough

1. Start the project using the [README](../README.md#run-the-demo). Show the last publication and the source orders and freshness charts. Point out the five-second demo cadence.
2. Run the schema fault command in the simulator terminal. Watch the incident list for a single alert. Open it and show the opening time, score, threshold, and first anomalous window.
3. Open the failed run, schema event, and source-window links. Explain that the job still read `amount_cents` while `raw.orders` exposed `total_cents`. The suggested action verifies the field's meaning and units before changing the mapping and reconciling totals.
4. Reset the simulator and wait for the UI to record **Recovered**. Inject the source stall. This time the producer heartbeat expires, orders drop to zero and the downstream run skips publication. Follow those records and show the different operator action.
5. Run the permission tests from the README. The runtime role can read a telemetry view. PostgreSQL rejects reads of raw rows and all tested writes, even with a read-write transaction.
6. Show the [measured results](results.md). If the schedule permits, run the offline mapping replay. The original field lookup fails and the revised mapping totals 6,588 cents from the same input.

Keep fixture mode available if the provider cannot be reached. The [rehearsal record](rehearsals.json) includes the incident IDs and citation IDs for both runs.

## Submission checklist

- Publish the reviewed repository and upload the [PowerPoint](Pipeline-Detective.pptx) to the organizer-approved presentation destination.
- Verify both links with judge-equivalent access.
- Confirm the rules for synthetic workloads, local hosting, presentation format, and link visibility.
- Run the model-backed evidence evaluation with the chosen provider and model before claiming model accuracy.
