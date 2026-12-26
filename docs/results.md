# Verification results

## Detector evaluation

Each cadence used 24 healthy training runs with seeds 100–123, separate threshold validation runs with seeds 1000–1009, and held-out runs with seeds 2000–2009. Each held-out seed produced one 32-window trace for each scenario. Traffic volumes and fault timing vary by seed. Both detectors use the same two-window persistence rule. Delay counts completed windows from fault onset, inclusive. The normal cadence is 60 seconds and the demo cadence is 5 seconds. The job interval matched the window at both cadences.

| Cadence | Detector | Schema detected | Median delay | Stall detected | Median delay | False incidents / 10 healthy runs |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 5 seconds | Isolation Forest + failure-count guard | 10/10 | 2 | 10/10 | 3 | 0 |
| 5 seconds | Raw Isolation Forest | 6/10 | 7.5 | 10/10 | 3 | 0 |
| 5 seconds | Freshness baseline | 10/10 | 2 | 10/10 | 3 | 0 |
| 60 seconds | Isolation Forest + failure-count guard | 10/10 | 2 | 10/10 | 3 | 0 |
| 60 seconds | Raw Isolation Forest | 10/10 | 2 | 10/10 | 2.5 | 0 |
| 60 seconds | Freshness baseline | 10/10 | 2 | 10/10 | 3 | 0 |

The freshness threshold matched the guarded detector's detection rate and median delay on these synthetic runs. At five seconds, the unguarded forest missed four schema runs. Healthy training data had zero failed runs, so the forest had no failure-count split. The production demo adds an explicit guard above the observed healthy maximum.

[Exact demo evaluation](evaluation-demo.json) · [Exact normal-cadence evaluation](evaluation-normal.json)

## Investigation and permissions

- The fixture investigator passed 5/5 schema and 5/5 stall cases at each cadence with verified High-confidence evidence. Removing corroboration resulted in Medium confidence in both cases. Fixture runs do not measure language-model accuracy.
- The model-backed evaluation was not run because no provider key was configured.
- The Compose test suite passed all 20 tests, including effective telemetry grants and denied raw reads, platform writes, schema changes, role switching, and temporary table creation under the runtime login.
- The offline schema replay failed on the original mapping and produced the expected 6,588 cents with the revised mapping.

## Live verification

[Two live fixture-mode rehearsals](rehearsals.json) record completed windows to alert, tool counts, diagnosis duration, citations, and recovery. The rehearsals exercise real PostgreSQL tables and the running Compose services. The browser check covered the dashboard, the schema evidence link, and alert acknowledgement.

All four live faults opened a single alert within two completed windows of the measured signal. The signal was the first failed-run window for schema faults and the first expired-heartbeat window for stalls. The first rehearsal restarted the worker during the schema incident and confirmed deduplication.

[Degraded investigation checks](degraded-investigation.json) confirm that the running app surfaced a missing schema check as Medium confidence. With the model key absent, it opened an alert and ended Inconclusive. Both incidents recorded recovery.

## Level 02 approval gate

The [live Level 02 rehearsal](level2-rehearsal.json) contains both generated packages, including their cited telemetry and proposed impact, risks, validation and rollback. Each fault opened one alert in two completed windows. Both remained 20 seconds stale while their packages awaited human approval. The separate presenter reset restored freshness and closed the unreviewed packages.

All 29 tests passed in Docker Compose with `RUN_PG_TESTS=1`. The suite covers denied platform writes, approval and rejection receipts, concurrent reviewers, recovery before review, and missing evidence or provider access. A separate Streamlit test with a temporary SQLite store exercised the review form and confirmed that recording approval left `changes_applied` false.

## Final-stage checks

The [final live rehearsal](final-rehearsal.json) exercised the original schema and stall scenarios and a third data-quality class. Each opened one High-severity incident after two completed windows, reached **Awaiting human approval** with High confidence, and remained stale until a separate presenter reset. The [exported packages and traces](examples/README.md) contain the actual cited records and the [usage declaration](usage.md) reconciles all ten tool calls.

The full suite passed 37 tests in Docker Compose with PostgreSQL permission checks enabled. Coverage includes send-back receipts and preservation of older reviews, severity independent of confidence, a correct and an unrelated quality check, and an unsupported dependency error. The unsupported case remains Inconclusive, retains the cited failing run and opens no approval package.
