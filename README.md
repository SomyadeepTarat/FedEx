# Pipeline Detective

Pipeline Detective alerts an on-call data engineer when the hourly revenue dataset stops refreshing. Level 01 detects the anomaly and links the records behind its diagnosis. Level 02 prepares a remediation recommendation and stops at a human approval gate. The live synthetic pipeline shows how a schema mismatch and a stalled producer can make the same dataset go stale.

[Design brief (PDF)](docs/design.pdf) · [Live judge walkthrough](docs/demo.md) · [Approval packages and traces](docs/examples/README.md) · [Usage declaration](docs/usage.md) · [Evaluation results](docs/results.md)

## Run the demo

Install Docker with the Compose plugin, start the Docker engine, and run the following from the repository root. The UI binds to loopback port 8501.

```sh
INVESTIGATOR_MODE=fixture docker compose up --build -d
```

Open [Pipeline Detective](http://127.0.0.1:8501). Wait for a successful publication and two recent healthy windows. Demo mode completes a window every five seconds, runs the aggregation every five seconds, and polls the UI once a second. The **fixture** investigator uses repeatable choices and exercises the same live tools, snapshots, and citation checks as the model-backed path.

Run these commands in a separate terminal.

| Command | What to watch for |
| --- | --- |
| `docker compose exec simulator python -m detective.simulator schema` | Orders continue. The job reports a missing field and publication stops. The diagnosis links the failed run, schema version, and continued input. |
| `docker compose exec simulator python -m detective.simulator healthy` | The simulator resets. Wait for **Recovered**, then trigger the next fault. |
| `docker compose exec simulator python -m detective.simulator stall` | Arrivals stop, the producer heartbeat expires, and a downstream run waits for input. The same dataset goes stale. |
| `docker compose exec simulator python -m detective.simulator quality` | Negative synthetic amounts are rejected by the job. The investigator cites the failed run and the matching input check. |
| `docker compose exec simulator python -m detective.simulator missing` | After resetting and observing recovery, trigger a schema mismatch with its version evidence withheld. Expect Medium evidence strength and an open schema check. |
| `docker compose down` | Stops the services and preserves both data volumes. |

The simulator reset restores the original field for the schema scenario and removes injected invalid pending orders for the quality scenario. These presenter controls run separately from the investigator. Start a new Compose project if reusing a deployment with an older PostgreSQL volume, because PostgreSQL runs the new telemetry initialization only on fresh volumes. Set `DASHBOARD_PORT` to run a separate dashboard port.

### Review a remediation package

Open a High-confidence incident and scroll to **Remediation approval**. Review the proposed change, owner, impact, risks, validation steps, rollback trigger and rollback plan. The dashboard shows severity and failure domain on the incident. Export the package as JSON or readable Markdown, and download the investigation audit under **Investigation timeline**.

The investigator stops at **Awaiting human approval**. A human can approve, reject, or send the recommendation back with a rationale. The first recorded decision wins and appears in the incident timeline. A send-back closes that package version and records the revision request for follow-up. Decisions update only SQLite review metadata. The local demo uses a self-reported reviewer name. If the incident recovers before review, the package remains downloadable and closes to new decisions. Medium and Inconclusive diagnoses show the outstanding evidence checks. Previously completed Level 01 incidents remain available as history.

### Model-backed diagnosis

Set `OPENAI_API_KEY` in your private `.env` and leave `INVESTIGATOR_MODE=openai`. `OPENAI_MODEL` defaults to `gpt-4.1-mini`. Recreate the worker to apply environment changes.

```sh
docker compose up -d worker
```

The worker sends bounded synthetic telemetry to the OpenAI Responses API. An alert still opens without a key or during a provider outage. Its investigation becomes **Inconclusive** and displays the failed check. The no-key demo and deterministic tests work offline after the initial image build. Keep the project on a local trusted machine. Its Compose passwords are for the isolated demo network.

### Choose a cadence

`DEMO_MODE=0` selects 60-second windows. Set `WINDOW_SECONDS` and `JOB_SECONDS` to override the defaults, with a job interval at most the window length. Configure the cadence before starting a new Compose project and its volumes. The worker trains and saves a separate model artifact for each cadence and displays the training ranges alongside the live score.

## Architecture

```mermaid
flowchart LR
    P["Order producer"] --> O["raw.orders"]
    O --> J["aggregate_revenue"]
    J --> A["analytics.hourly_revenue"]
    P --> T["PostgreSQL telemetry views"]
    J --> T
    T -->|"Restricted reader"| D["Detection worker"]
    T -->|"Six bounded read tools"| I["Investigation worker"]
    D --> S["SQLite incidents and decisions"]
    I --> S
    I -->|"Versioned remediation proposal"| P2["SQLite approval package"]
    S --> U["Streamlit dashboard"]
    P2 --> U
    U -->|"Human decision only"| R["SQLite review receipt"]
```

- The simulator owns the platform schemas and credentials. The worker receives a different PostgreSQL login with SELECT on six curated views, no role memberships, read-only transactions, and short statement timeouts. The dashboard receives only SQLite access for the incident view, acknowledgements and human review receipts.
- An Isolation Forest scores finalized windows using order count, failed run count, and freshness. A failure count beyond the healthy training range triggers an explicit guard. Detection opens one incident on two consecutive outliers, and missing or incomplete windows break the streak. Two complete normal windows with restored source activity and freshness record recovery.
- The investigator can call only the six scoped tools. It shares a six-call, 30-second budget across any restart and permits one transient provider retry. SQLite stores completed checks and evidence snapshots. Citation validation and confidence rules run in application code. An unsupported failure with a cited failed run can remain Inconclusive with a specific evidence request.
- A direct failure plus a matching independent record can earn High confidence. Medium indicates partial corroboration. Low remains Inconclusive. Recovery is recorded separately from the diagnosis.

## Verify

```sh
# Includes effective grants and denied platform writes on this local instance.
docker compose exec -T -e RUN_PG_TESTS=1 worker python -m pytest -q

# Deterministic held-out results at the running cadence.
docker compose exec -T worker python -m detective.evaluate

# Optional paid provider evaluation on held-out synthetic evidence.
docker compose exec -T worker python -m detective.evaluate --model-backed

# Replay a schema mapping change on identical synthetic input.
docker compose exec -T worker python -m detective.replay
```

For local development without PostgreSQL, install `requirements.txt` into a Python 3.11 or 3.12 virtual environment and run `python -m pytest -q`. Runtime PostgreSQL permission checks are enabled only for a disposable platform via `RUN_PG_TESTS=1`.

To reproduce the automated live rehearsals, use an explicitly named disposable project. The rehearsal injects synthetic faults, checks that the packages stop at the gate, and confirms continued staleness while they are pending. The harness resets the simulator between scenarios and restarts the worker during the first schema incident.

```sh
INVESTIGATOR_MODE=fixture docker compose -p pipeline-detective-demo up -d --build
python -m detective.rehearse pipeline-detective-demo --output docs/final-rehearsal.json --artifacts docs/examples
docker compose -p pipeline-detective-demo down
```

Implementation references are available in the [Compose startup guide](https://docs.docker.com/compose/how-tos/startup-order), [PostgreSQL role privileges](https://www.postgresql.org/docs/17/ddl-priv.html), [Isolation Forest reference](https://scikit-learn.org/stable/modules/generated/sklearn.ensemble.IsolationForest.html), [Streamlit fragments guide](https://docs.streamlit.io/develop/concepts/architecture/fragments), and [OpenAI function calling guide](https://developers.openai.com/api/docs/guides/function-calling).
