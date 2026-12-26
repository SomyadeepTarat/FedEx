"""Separate observed business impact from diagnostic certainty."""
DOMAINS = {
    "schema_mismatch": "Schema / data contract",
    "source_stall": "Ingestion / source availability",
    "invalid_order_amounts": "Data quality",
}


def classify(observations: list[dict], cause: str = "unknown") -> dict:
    latest = observations[-1] if observations else {}
    window = latest.get("observed_at", 0) - latest.get("window_start", 0)
    stale = latest.get("freshness", 0)
    failures = sum(row.get("failures", 0) for row in observations)
    if window > 0 and (stale >= 2 * window or latest.get("last_publish") is None):
        severity, reason = "High", "Publication is at least two windows late or no successful publication is visible."
    elif failures or (window > 0 and stale >= window):
        severity, reason = "Medium", "The confirmed alert shows a job failure or at least one window of publication delay."
    else:
        severity, reason = "Low", "The alert has not yet shown a job failure or a full window of publication delay."
    domain = DOMAINS.get(cause) or ("Transformation / job execution" if failures else "Undetermined")
    return {"severity": severity, "severity_reason": reason, "failure_domain": domain}
