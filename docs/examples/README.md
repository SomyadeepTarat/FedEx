# Live approval packages and investigation traces

The samples came from the [final rehearsal](../final-rehearsal.json) in fixture mode with live PostgreSQL telemetry. Each package was exported at **Awaiting human approval**. The trace includes the later presenter reset and recovery as separate events.

| Incident | Human-readable approval | Approval JSON | Investigation audit |
| --- | --- | --- | --- |
| Schema rename | [Read](schema-approval.md) | [JSON](schema-approval.json) | [Trace](schema-trace.json) |
| Producer stall | [Read](stall-approval.md) | [JSON](stall-approval.json) | [Trace](stall-trace.json) |
| Invalid order amounts | [Read](quality-approval.md) | [JSON](quality-approval.json) | [Trace](quality-trace.json) |

The traces contain timestamps, observed signals, tool-check outcomes, retrieved evidence, proposed and verified causes, confidence criteria, missing evidence and measured usage. A separate holdout test returns Inconclusive for an unsupported dependency error and preserves the cited failed job run.
