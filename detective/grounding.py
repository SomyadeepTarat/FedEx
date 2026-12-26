"""Translate verified claims into operator-facing diagnoses."""
from detective.config import DATASET, JOB, SOURCE, UPSTREAM
from detective.telemetry import Scope, belongs, object_schema

SCHEMA_CAUSE = "schema_mismatch"
STALL_CAUSE = "source_stall"
QUALITY_CAUSE = "invalid_order_amounts"
COMPONENTS = {SCHEMA_CAUSE: JOB, STALL_CAUSE: SOURCE, QUALITY_CAUSE: JOB, "unknown": "unknown"}
CLAIM_SCHEMA = object_schema({
    "cause": {"type": "string", "enum": list(COMPONENTS)},
    "dataset": {"type": "string", "enum": [DATASET]},
    "component": {"type": "string", "enum": list(dict.fromkeys(COMPONENTS.values()))},
    "evidence_ids": {"type": "array", "items": {"type": "string"}},
})


def issue(reason: str, evidence_ids: list[str] | None = None) -> dict:
    return dict(
        cause="unknown", dataset=DATASET, component="unknown", confidence="Low",
        what="The revenue refresh was anomalous.", why="The cause could not be verified.",
        criteria=[], evidence_ids=evidence_ids or [], missing=[reason],
        action=f"Check the aggregate job outcome, input schema version and producer heartbeat around the alert. {reason}",
        verify="Confirm a successful publication and two healthy, complete windows.",
    )


def failure_signals(records: list[dict], scope: Scope) -> tuple[list, list]:
    runs = [row for row in records if row["tool"] == "get_job_runs" and row["observed_at"] > scope.causal_start]
    failures = [row for row in runs if row["status"] == "failed" and row["input_count"] > 0
                and row["error_code"] == "missing_field" and row["missing_field"] == "amount_cents"]
    waits = [row for row in runs if row["status"] == "waiting" and row["input_count"] == 0]
    return failures, waits


def corroborating_schema(records: list[dict], failure: dict, scope: Scope) -> list:
    return [row for row in records if row["tool"] == "get_schema_changes" and row["dataset_id"] == UPSTREAM
            and row["version"] == failure["schema_version"] and row["amount_field"] == "total_cents"
            # Version equality proves order when both events share a UTC second.
            and scope.causal_start < row["observed_at"] <= failure["observed_at"]]


def corroborating_source(records: list[dict], wait: dict, scope: Scope) -> tuple[list, list]:
    health = [row for row in records if row["tool"] == "get_source_health"]
    expired = [row for row in health if row["heartbeat_expired"] and row["orders"] == 0
               and row["observed_at"] - scope.window < wait["observed_at"] <= row["observed_at"]
               and row["producer_at"] is not None and row["producer_at"] < wait["observed_at"]]
    prior = [row for row in health if row["orders"] > 0 and not row["heartbeat_expired"]
             and any(row["observed_at"] < sample["observed_at"] for sample in expired)]
    return expired, prior


def verify_claim(claim: dict, retrieved: dict, scope: Scope) -> dict:
    if type(claim) is not dict or set(claim) != set(CLAIM_SCHEMA["properties"]):
        raise ValueError("Diagnosis fields did not match the expected structure.")
    category, ids = claim["cause"], claim["evidence_ids"]
    if (type(category) is not str or category not in COMPONENTS or claim["dataset"] != DATASET
            or claim["component"] != COMPONENTS[category] or type(ids) is not list or len(ids) > 16
            or any(type(key) is not str or key not in retrieved or not belongs(retrieved[key], scope) for key in ids)):
        raise ValueError("Diagnosis included invalid categories, entities or evidence citations.")
    ids = list(dict.fromkeys(ids))
    records = [retrieved[key] for key in ids]
    all_records = [row for row in retrieved.values() if belongs(row, scope)]
    if category == "unknown":
        failed = [row for row in records if row["tool"] == "get_job_runs"
                  and row["status"] == "failed" and row["observed_at"] > scope.causal_start]
        reason = ("A job failed, but the retrieved evidence did not establish a supported cause. "
                  "Obtain diagnostic records for the failing step." if failed else
                  "Determine which direct failure signal is present in the cited time window.")
        result = issue(reason, ids)
        if failed:
            result["criteria"] = ["A cited aggregation run failed inside the incident window."]
        return result

    # Every rule evaluates both the cited subset and the retrieved records for conflicts.
    supported = [cause for cause, rule in VALIDATORS.items()
                 if rule(all_records, all_records, scope, [])["confidence"] == "High"]
    if len(supported) > 1:
        return issue("The retrieved records support multiple causes. Check which failure first blocked publication.", ids)
    return VALIDATORS[category](records, all_records, scope, ids)


def verify_schema(records, all_records, scope, ids):
    failures, _ = failure_signals(records, scope)
    all_failures, _ = failure_signals(all_records, scope)
    if not failures:
        return issue("Locate a failed aggregation run with the structured missing-field error.", ids)
    # Use the first matching failure to establish the timeline.
    first = min((row for row in all_failures if row["schema_version"] == failures[0]["schema_version"]),
                key=lambda row: row["observed_at"])
    schema = corroborating_schema(records, first, scope)
    live_counts = [row for row in records if row["tool"] == "get_metric_windows"
                   and row["observed_at"] - scope.window < first["observed_at"] <= row["observed_at"]
                   and row["orders"] > 0]
    criteria = ["Aggregation failed on a structured amount_cents error with pending input."]
    missing = []
    if schema:
        criteria.append("An earlier raw.orders transition introduced total_cents in the failing schema version.")
    else:
        missing.append("Inspect the raw.orders schema transition and verify which field replaced amount_cents.")
    if live_counts:
        criteria.append("The source continued to deliver orders during the failure.")
    why = ("The job still queried amount_cents after the input schema exposed total_cents."
           if schema else "The job could not read amount_cents. The input schema transition is unverified.")
    return dict(cause=SCHEMA_CAUSE, dataset=DATASET, component=JOB, confidence="High" if schema else "Medium",
                what="The revenue aggregation failed with orders waiting to be processed.", why=why,
                evidence_ids=ids, criteria=criteria, missing=missing,
                action=("Verify that total_cents has the same meaning and currency units, then update the aggregation mapping."
                        if schema else "Inspect field metadata and verify the replacement field and currency units before updating the mapping."),
                verify="Check a successful refresh and reconcile the hourly totals against the input.")


def verify_stall(records, all_records, scope, ids):
    _, waits = failure_signals(records, scope)
    if not waits:
        return issue("Find a downstream run that waited with zero new input.", ids)
    expired, prior = max((corroborating_source(records, wait, scope) for wait in waits),
                         key=lambda pair: (bool(pair[0]), bool(pair[1])))
    contradicted = any(
        row["tool"] == "get_source_health" and not row["heartbeat_expired"] and row["orders"] > 0
        and any(row["observed_at"] - scope.window < wait["observed_at"] <= row["observed_at"] for wait in waits)
        for row in all_records
    )
    if contradicted and not expired:
        return issue("A current producer heartbeat and positive input contradict a source stall. Check delivery to the job.", ids)
    criteria = ["A downstream run waited with zero input and skipped publication."]
    if expired:
        criteria.append("The producer heartbeat expired in a window with zero arrivals.")
    if prior:
        criteria.append("Earlier source counts confirm input fell from positive to zero.")
    high = bool(expired and prior)
    missing = [] if high else ["Compare producer heartbeat expiry and input counts before and during the first waiting run."]
    return dict(cause=STALL_CAUSE, dataset=DATASET, component=SOURCE, confidence="High" if high else "Medium",
                what="The revenue aggregation skipped publication while waiting for input.",
                why=("The producer stopped delivering orders and its heartbeat expired." if high
                     else "The run had no new input. The cause is provisionally attributed to the producer."),
                evidence_ids=ids, criteria=criteria, missing=missing,
                action="Inspect producer health and heartbeat, then resume delivery through its normal operating procedure.",
                verify="Confirm the heartbeat and order counts recover and the aggregation publishes again.")



def verify_quality(records, all_records, scope, ids):
    runs = [row for row in records if row["tool"] == "get_job_runs" and row["status"] == "failed"
            and row["observed_at"] > scope.causal_start and row["error_code"] == "invalid_amounts"
            and row["input_count"] > 0]
    if not runs:
        return issue("Locate a cited aggregation run rejected by its input validation.", ids)
    corroborated = any(
        check["tool"] == "get_quality_checks" and check["check_code"] == "nonnegative_amount_cents"
        and check["run_id"] == run["evidence_id"] and run["observed_at"] == check["observed_at"]
        and 0 < check["invalid_count"] <= run["input_count"]
        for run in runs for check in records
    )
    criteria = ["The aggregation reported that it rejected invalid order amounts."]
    missing = []
    if corroborated:
        criteria.append("A same-run quality check counted order amounts below zero in the input batch.")
    else:
        missing.append("Retrieve the matching input-quality check and its count of invalid orders.")
    return dict(
        cause=QUALITY_CAUSE, dataset=DATASET, component=JOB,
        confidence="High" if corroborated else "Medium",
        what="The revenue job rejected a batch and skipped publication.",
        why=("Negative amounts violated the nonnegative input contract and caused the job to reject the batch."
             if corroborated else "The job reported invalid amounts. The failed input check remains unverified."),
        evidence_ids=ids, criteria=criteria, missing=missing,
        action="Verify the treatment of negative amounts with the data owner and assess the affected batch.",
        verify="Reconcile valid and quarantined orders before checking for fresh publication.",
    )


VALIDATORS = {
    SCHEMA_CAUSE: verify_schema,
    STALL_CAUSE: verify_stall,
    QUALITY_CAUSE: verify_quality,
}
