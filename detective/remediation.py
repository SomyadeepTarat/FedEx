"""Build a reviewable proposal from a verified diagnosis. No execution interface."""
from detective.config import DATASET, JOB, SOURCE
from detective.grounding import QUALITY_CAUSE, SCHEMA_CAUSE, STALL_CAUSE

PLANS = {
    SCHEMA_CAUSE: {
        "title": "Update the revenue aggregation field mapping",
        "owner": "Revenue aggregation owner",
        "change": (
            "Confirm the producer contract for total_cents, then propose a reviewed consumer change "
            "to read total_cents for the affected schema version. Keep raw.orders unchanged."
        ),
        "impact": (
            f"{JOB} can publish {DATASET} again after the mapping is corrected. "
            "Hourly revenue consumers may see revised totals for affected hours if pending orders are reconciled."
        ),
        "risks": [
            "A field with different currency units or semantics can produce incorrect totals.",
            "Replaying pending orders may duplicate revenue or omit late arrivals.",
            "Consumers using an older producer schema may still require the original mapping.",
        ],
        "validation": [
            "Verify the field type, currency units and meaning against the producer contract.",
            "Replay identical synthetic fixtures in isolation. Check counts and sum in cents, "
            "including late, duplicate and previously processed orders.",
            "For a future separately authorized change, require a successful publication, reconciled "
            "hourly totals and two consecutive fresh windows.",
        ],
        "rollback_trigger": "A failed publication, unexpected row counts or any unexplained totals mismatch.",
        "rollback": (
            "Keep the previous consumer revision and the pre-change checkpoint available. "
            "If reverting the mapping would make the new schema unreadable, pause publication. "
            "Reconcile any partially published hours and restore a compatible producer/consumer pair "
            "before replaying pending rows."
        ),
    },
    STALL_CAUSE: {
        "title": "Resume order delivery from a verified checkpoint",
        "owner": "Order producer owner",
        "change": (
            f"Confirm the health of {SOURCE} and its last committed delivery checkpoint. "
            "Have the producer owner review a controlled resume through the established runbook."
        ),
        "impact": (
            f"New and buffered orders can reach {JOB} and refresh {DATASET}. "
            "The backlog may delay consumption or increase downstream load during catch-up."
        ),
        "risks": [
            "Resuming from the wrong checkpoint can duplicate orders or leave gaps.",
            "Starting two producers can duplicate delivery. A burst can overload aggregation.",
            "A current heartbeat alone does not prove orders are reaching the consumer.",
        ],
        "validation": [
            "Check producer health, the last committed checkpoint and downstream capacity before resuming.",
            "Use isolated replay to verify duplicate handling and checkpoint continuity.",
            "For a future separately authorized resume, confirm renewed heartbeat, positive arrivals, "
            "a successful aggregation, two fresh windows and reconciled counts.",
        ],
        "rollback_trigger": "Unexpected duplicates, delivery gaps or downstream saturation.",
        "rollback": (
            "Pause the resumed producer through its runbook and preserve the observed checkpoint and buffered orders. "
            "Trace and reconcile any partial delivery before resuming from a verified offset."
        ),
    },
    QUALITY_CAUSE: {
        "title": "Investigate and quarantine invalid order amounts",
        "owner": "Orders data owner",
        "change": "Verify the sign convention with the producer. Propose isolating the affected records for correction "
                  "and replay through the existing input-contract checks.",
        "impact": "Hourly revenue can refresh from validated orders. Quarantined orders may delay or revise affected totals.",
        "risks": [
            "Some negative amounts could represent legitimate refunds under a different contract.",
            "Excluding valid orders would understate revenue. Replaying twice could overstate it.",
        ],
        "validation": [
            "Confirm the contract and reconcile accepted and quarantined counts on isolated fixtures.",
            "Check totals, checkpoint continuity and idempotent replay before proposing a release.",
            "After a separately authorized change, require a successful publication and two fresh windows.",
        ],
        "rollback_trigger": "Unexplained changes in counts or revenue, missing refunds, or duplicate delivery.",
        "rollback": "Pause the proposed replay, retain quarantined inputs and the original checkpoint, "
                    "and reconcile partial publications before any further release.",
    },
}


def build_package(incident, diagnosis: dict, evidence: dict, created: int) -> dict | None:
    plan = PLANS.get(diagnosis["cause"])
    if not plan or diagnosis["confidence"] != "High" or diagnosis["missing"] or not diagnosis["evidence_ids"]:
        return None
    return {
        "package_id": f'{incident["id"]}/remediation-v1',
        "version": 1,
        "incident_id": incident["id"],
        "incident_opened_at": incident["opened"],
        "first_anomalous_window_ended_at": incident["anchor"],
        "created_at": created,
        "dataset": incident["dataset"],
        "component": diagnosis["component"],
        "triage": diagnosis["triage"],
        "diagnosis": {
            "cause": diagnosis["cause"],
            "summary": diagnosis["why"],
            "confidence": diagnosis["confidence"],
            "evidence_ids": diagnosis["evidence_ids"],
        },
        "evidence": [evidence[key] for key in diagnosis["evidence_ids"]],
        **plan,
    }
