# Pipeline Detective

**Product requirements document · Level 01 hackathon submission**  
**Status:** Proposed for implementation  
**Audience:** Hackathon engineering team, demo operator, and reviewers

## 1. Product goal

When a live data pipeline behaves abnormally, an on-call data engineer needs to know what broke, where it broke, why it happened, and what to do next. Pipeline Detective detects anomalies in pipeline telemetry, investigates with read-only tools, and delivers an alert followed by an evidence-backed diagnosis and a proposed next action.

Level 01 is complete when a judge can start the project from the public repository, trigger two different faults with the same visible symptom, and inspect how the agent reaches different diagnoses. The submission includes a GitHub repository link and a presentation link.

### Scope decisions

- Use a continuously running local platform that generates **synthetic order events**. The pipeline and telemetry run live during the demo.
- Investigate one pipeline, one derived dataset, and two seeded fault types. Support a third investigation outcome when the evidence is insufficient.
- Alert users in the application. External paging, messaging, and email integrations are outside the MVP.
- Recommend fixes in Level 01. The agent has read-only access to every investigated system. Any fix validation runs on a separate, disposable offline replay outside the investigation workflow. Live remediation is outside Level 01 scope.
- Assume the organizers accept a local live platform and a synthetic workload. Confirm any organizer-specific constraints on datasets, hosting, presentation format, and link visibility before submission.

## 2. User experience

1. The engineer opens the dashboard and sees pipeline health, the latest completed window, and the trend for source activity and data freshness.
2. An anomaly opens an incident. The application immediately shows the affected dataset, detection time, and abnormal metrics. The incident status reads **Investigating**.
3. The agent inspects bounded evidence from the pipeline. The incident timeline shows which checks completed and links to evidence records.
4. The incident updates to **Diagnosed** or **Inconclusive**. The engineer sees what happened, where, why, the confidence level, supporting evidence, and a proposed next action. An inconclusive result identifies what is missing.
5. When freshness and source activity recover for two consecutive complete windows, the UI records **Recovered** as an observation. Diagnosis status and current pipeline health remain separate fields.

### Incident details required

| Field | Display |
|---|---|
| Detection | Incident ID, affected dataset, first anomalous window, opening time, anomaly score and threshold |
| Impact | Last successful refresh, current freshness delay, affected job or upstream source when known |
| Diagnosis | What happened, where it happened, likely cause, confidence, and unresolved alternatives when relevant |
| Evidence | Timestamp, source, plain-language observation, and stable link for each cited record |
| Next action | Concrete action for the operator and a way to verify recovery |
| Investigation state | Investigating, Diagnosed, or Inconclusive, plus telemetry and recovery status |

## 3. Live platform and demo scenarios

Use the following pipeline. Keep the normal event rate variable, with a repeatable seed for evaluation.

```text
Order producer → raw.orders → aggregate_revenue job → analytics.hourly_revenue
                     ↓                  ↓
                Source counts     Run records and schema metadata
                            ↓
                   Complete telemetry windows
```

The aggregate job refreshes an **hourly revenue dataset** on a shorter cadence during the demo. Use a configurable window and job interval. Start with 60-second windows normally and 5-second windows in demo mode, with a separately trained detector for each mode. In the demo, show the shortened cadence on screen.

| Scenario | Live effect | Expected diagnosis and evidence | Proposed action |
|---|---|---|---|
| Healthy | Orders arrive and the revenue view refreshes | No incident during the rehearsed baseline | No action |
| Schema rename | Orders keep arriving, the aggregation fails, and the revenue dataset goes stale | First failed run follows the schema version change. Run error identifies `amount_cents`, and schema metadata shows `total_cents`. Source counts show incoming orders | Update the aggregation mapping after verifying the new field has the same meaning and units |
| Source stall | No new orders arrive, successful publication stops, and the same revenue dataset goes stale | A producer heartbeat expires, input counts drop, and the run record shows the job is waiting for input | Inspect producer health and resume delivery. Verify that input and refreshes recover |
| Missing evidence | The alert fires, but schema or producer evidence is unavailable | Inconclusive or lower-confidence diagnosis with the missing check named | Give the operator a specific evidence check to perform |

**Demo semantics.** The producer writes a heartbeat separately from order counts. The aggregate job records a no-input run and skips publication when there is no new input. Freshness is measured from the last successful publication. These are explicit product choices for the demo pipeline. A separate telemetry heartbeat distinguishes unavailable metrics from a legitimate count of zero.

**Fault isolation.** Fault controls belong only to the simulator and are operated by the presenter. Expected answers, scenario names, and fault control commands are unavailable to the model and are excluded from detector features. Use a fresh demo run or wait for recovery before triggering the second fault.

## 4. Architecture

| Component | Proposed implementation | Responsibility |
|---|---|---|
| Live platform | Docker Compose, PostgreSQL, Python worker | Generate orders, refresh the derived dataset, record structured telemetry, inject demo faults through simulator-only commands |
| Detection worker | Python and scikit-learn Isolation Forest | Read complete metric windows, compute anomaly scores, open and deduplicate incidents, and record observed recovery |
| Investigator | Python orchestration and a configurable tool-calling model | Choose read-only evidence calls and return a structured diagnosis |
| Incident store | Separate SQLite application database on a persistent volume | Persist incidents, detector decisions, evidence snapshots, and investigation status |
| Dashboard | Streamlit | Render pipeline health, alerts, incident details, and evidence links |
| Offline evaluation | Python CLI, fixtures, and pytest | Run detector comparisons, investigator scenarios, permission tests, and optional offline replay |

Use a simple polling loop and one investigation worker for the hackathon. Persist job state and enforce a unique active incident per pipeline and anomaly type. Save progress after each state change so a worker restart can resume an incomplete investigation with a bounded retry. The platform simulator owns its write credentials. The detection worker and investigator read telemetry through a restricted role and write incident state only to the application store.

### 4.1 Telemetry contract

Persist UTC timestamps and use stable IDs for pipelines, jobs, runs, schema versions, and evidence records. Illustrative fields follow.

- **Metric window** — pipeline ID, window start and end, order count, failed run count, freshness in seconds, telemetry heartbeat, completeness.
- **Job run** — run ID, job ID, start and end, status, input count, dataset reference, schema version, sanitized error code and summary.
- **Schema event** — event ID, dataset ID, recorded time, version, allowlisted field names and types.
- **Producer health** — source ID, heartbeat time, bounded counts.
- **Lineage** — pipeline ID, dataset IDs, job IDs, upstream and downstream relationships.

## 5. Detection requirements

- **DET-01.** Train Isolation Forest on finalized healthy windows containing order count, job failure count, and dataset freshness. Use healthy data with normal volume variation and transient stalls. Save the model, feature order, cadence, training seed, and threshold together. Load only bundled or locally generated model artifacts.
- **DET-02.** Choose the alert threshold and two-window persistence rule using a validation split. Hold out separate runs for evaluation. Split by run or time block to keep nearby windows from leaking across splits.
- **DET-03.** Score each complete window once. Open an incident on the second consecutive outlier and retain the first abnormal window as the investigation anchor. Deduplicate further windows into the open incident. Use two consecutive complete windows with normal score and restored freshness and source health to mark recovery.
- **DET-04.** Show model status and latest scored window. Represent stale or incomplete telemetry as degraded monitoring. Skip scoring an incomplete window and break the consecutive-window streak across gaps. Seed a healthy baseline so the model can score live windows immediately after the demo services are ready.
- **DET-05.** Implement a freshness-threshold detector as an evaluation baseline and compare it with Isolation Forest on the same held-out runs. Report event detection rate, false incidents per healthy run, and delay in completed windows. Show compared results even if the baseline wins.
- **DET-06.** Show the raw signal values and recent healthy ranges alongside the score. Treat these as observations for investigation. Keep the anomaly score separate from diagnostic confidence.

## 6. Investigation requirements

### Read-only tools

| Tool | Returns |
|---|---|
| `get_lineage(dataset_id)` | Upstream datasets and jobs for the affected dataset |
| `get_metric_windows(pipeline_id, start, end)` | Recent complete windows around the incident and their source IDs |
| `get_job_runs(job_id, start, end)` | Recent job outcomes, counts, and structured errors |
| `get_schema_changes(dataset_id, start, end)` | Schema version events and field metadata |
| `get_source_health(source_id, start, end)` | Producer heartbeats and bounded source counts |

- **INV-01.** Start from the incident signal. Let the model select tools based on observed evidence. Cap the first investigation at six calls and a 30-second wall-clock budget. Validate tool arguments, entity membership in the incident's pipeline, time bounds, and result limits.
- **INV-02.** Return structured fields for cause category, affected dataset and component, what happened, why it happened, evidence IDs, missing evidence, and proposed action. Supported categories are schema mismatch, source stall, and unknown. The category may be unknown when other explanations remain plausible.
- **INV-03.** Verify citations against records actually retrieved for the incident. Check that the cited records match the entities and time window and satisfy the structured evidence predicates for the proposed cause. Store resolved records with the incident so details remain inspectable after the investigation finishes.
- **INV-04.** Assign confidence in application code. **High** requires a matching direct failure signal and corroboration from another telemetry source within the causal window. **Medium** requires direct evidence with corroboration missing or partial. **Low** applies when key evidence is unavailable, contradictory, or merely coincident. Low-confidence incidents remain Inconclusive. Display the criteria that were met. These labels describe evidence strength.
- **INV-05.** For a high-confidence schema mismatch, require a structured missing-field error from the failing job and an earlier matching schema transition for that input. For a high-confidence source stall, require an expired producer heartbeat, falling input counts, and a downstream run waiting for input.
- **INV-06.** If the provider is unavailable, a tool times out, or output validation fails, preserve the alert and collected evidence. Permit at most one retry for a transient provider failure within the time budget. End with Inconclusive and surface the failed or missing check.

### Read-only enforcement

- Provision a dedicated PostgreSQL role with access only to curated telemetry views. Apply read-only transactions and short query timeouts. Check effective grants, including inherited and default grants. Restrict access to raw order rows, platform secrets, writes, role changes, and schema changes.
- Use fixed, parameterized queries behind the typed tools. The model has no database credentials, arbitrary SQL tool, shell, HTTP fetch tool, or access to the simulator controls.
- Treat telemetry strings as untrusted. Limit metadata and sanitize errors before model calls. Keep raw orders, secrets, and user data outside model context.
- Show a permission test that confirms a telemetry view is readable and attempts to modify platform rows and schema are denied under the investigation role. Run these checks against the disposable test platform.

## 7. Alerts and proposed fixes

- **ACT-01.** The dashboard shows a single new alert within one UI poll after the incident opens. Target a one-second poll in demo mode. A provider outage must still produce the initial alert.
- **ACT-02.** Attach the diagnosis and action to the existing alert when investigation completes. Acknowledging an alert updates only incident application state.
- **ACT-03.** Phrase the proposed fix as an operator action with a validation step. For the schema scenario, verify the new field represents the same currency units, update the mapping, and check a successful refresh and aggregate totals. For the stall, verify the producer heartbeat and resume delivery through its normal operational procedure.
- **ACT-04.** If time and competition rules permit, demonstrate the schema mapping recommendation with a presenter-run offline replay. Feed identical synthetic fixture data through the original and revised mapping, then compare the failure state and expected totals. Keep this replay isolated from the live pipeline, and include clear evidence of its result in the demo.
- **ACT-05.** A future stage may add remediation after the organizers authorize it. Any executor would be a separate service with scoped permissions, explicit approval, and rollback or recovery procedures.

## 8. Verification and acceptance

The following are proposed acceptance targets. Publish actual results and the exact evaluation configuration in the repository.

| Check | Level 01 acceptance |
|---|---|
| Fresh checkout | A teammate follows the README from a clean checkout and runs both faults end to end. One provider key is the only external secret required for model-backed diagnosis |
| Live detection | Both seeded demo faults open exactly one incident within three completed windows after their telemetry first reflects the failure |
| Healthy traffic | No alert during the scripted healthy demo and at most one false incident across 10 held-out healthy runs |
| Held-out faults | Evaluate at least 10 runs per fault with varied timing and traffic. Target detection in at least 9 of 10 runs for each fault. Publish event detection rate and median delay for the ML detector and freshness baseline |
| Diagnostic accuracy | On five held-out evidence traces per fault, target at least four correct model-backed diagnoses per fault with supporting citations. Record the tested model and results |
| Grounding | Reject fabricated IDs and evidence outside the incident scope. Passing citations must substantiate the cause claims reviewed in evaluation |
| Missing evidence | Removing critical corroboration prevents High confidence. Conflicting or absent direct evidence can produce Inconclusive |
| Permissions | Read succeeds and platform update, insert, delete, and schema alteration fail under the runtime investigation role |
| Model outage | Alert appears and the incident ends Inconclusive with the reason and any collected evidence |
| Restart and recovery | Reprocessing a window or restarting the worker creates no duplicate alert. Healthy windows record observed recovery |
| Demo readiness | Rehearse the full judge flow twice. Record actual detection delay, investigation duration, tool call count, and provider usage when available |

Tests should cover window gaps, thresholds and persistence, duplicate delivery, citations and confidence predicates, role grants, a full pipeline run per fault, and the provider failure path. Include a deterministic fixture-backed evaluation path for repeatable CI and a separately identified model-backed run for agent quality. Treat the small evaluation suite as hackathon evidence about these scenarios.

## 9. Build milestones

| Milestone | Work | Exit check |
|---|---|---|
| 1. Live vertical slice | Compose, simulator, healthy ingestion and aggregation, permission setup, schema fault, and a basic live dashboard | Orders and refreshes advance in real time. The schema fault stops publication and produces queryable evidence |
| 2. ML and alerts | Extract features, train reproducibly, score live windows, persist and display incident state | The detector opens one alert on the live schema fault and evaluation can run against the freshness baseline |
| 3. Agent and second scenario | Implement tools, model loop, confidence gates, evidence panel, source stall, and recommended actions | Both faults produce different diagnoses and cited evidence for the same stale dataset |
| 4. Submission hardening | Permission tests, evaluation, clean checkout, demo rehearsal, repository and slide deck | A teammate can reproduce the demo and open both submission links from the intended judge access context |

If time is tight, ship the two live scenarios, in-app alerting, evidence viewer, and permission tests before adding offline fix replay or polish.

## 10. Submission package

### GitHub repository

- Dedicated project repository with source, Compose configuration, pinned dependencies, `.env.example`, tests, and reproducible training and evaluation inputs or generators. Keep actual secrets out of the repository.
- README with project pitch, architecture diagram, read-only permission model, prerequisites, clean checkout instructions, start and stop commands, simulator-only fault commands, and expected screenshots or outputs.
- Actual evaluation results, tested model and cadence, and documented limitations. Include instructions for running without a provider key to exercise the simulator, detector, and deterministic verification path.
- Link to the presentation. Verify reviewer access after publication.

### Presentation

1. **Problem.** A stale revenue dataset creates a symptom. The engineer has to locate the cause.
2. **Architecture.** Follow a live signal through telemetry, ML detection, tool calls, and the incident. Mark where read-only platform access is enforced.
3. **Demo.** Show healthy traffic, inject the schema rename, open the alert, and click the evidence. Show the second incident or its rehearsed capture if the demo slot is short.
4. **Diagnosis and action.** Compare the schema mismatch and source stall. Explain confidence and show the proposed fix and its validation. Include offline replay only if it was implemented and verified.
5. **Results and links.** Show measured ML and baseline results, model-backed diagnosis results, the permission test, and links to the repository and presentation.

### Judge demo script

1. Open the dashboard and show a recent successful refresh.
2. Trigger the schema rename from a separate simulator terminal.
3. Point to the alert and abnormal measurements while the investigation runs.
4. Open the diagnosis and follow its links to the failed run, schema version, and continued input.
5. Reset or start a fresh demo run. Trigger the source stall and show the same symptom with different evidence and a different proposed action.
6. Show the denied-write check and evaluation results. Keep a rehearsed recording or screenshots as fallback if the venue or model provider is unavailable.

### Submission form

- **GitHub repository link** — pending implementation and publication
- **Presentation link** — pending deck creation and sharing
