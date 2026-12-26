"""Export public investigation decisions and their evidence."""
import json
from datetime import datetime, timezone
from pathlib import Path


def utc(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


def incident_trace(store, incident) -> dict:
    incident_id = incident["id"]
    result = json.loads(incident["result"]) if incident["result"] else {}
    timeline = store.query("SELECT created,note,evidence FROM timeline WHERE incident=? ORDER BY id", (incident_id,))
    return {
        "incident_id": incident_id,
        "dataset": incident["dataset"],
        "status": incident["status"],
        "opened_at": incident["opened"],
        "recovered_at": incident["recovered"],
        "triage": store.incident_triage(incident, result),
        "signals": store.incident_signal(incident),
        "checks": [
            {"at": row["created"], "observation": row["note"], "evidence_ids": json.loads(row["evidence"])}
            for row in timeline
        ],
        "causal_chain": {key: result[key] for key in ("proposed_cause", "cause", "what", "why", "criteria",
                                                       "confidence", "evidence_ids", "missing")
                         if key in result},
        "evidence": list(store.evidence(incident_id).values()),
        "usage": {
            "model": result.get("model"),
            "tool_calls": incident["calls"],
            "provider_retries": incident["provider_retries"],
            "input_tokens": incident["tokens_input"],
            "output_tokens": incident["tokens_output"],
        },
    }


def approval_markdown(package: dict) -> str:
    diagnosis = package["diagnosis"]
    triage = package.get("triage", {})
    lines = [
        f'# {package["title"]}', "",
        f'**{package["approval_status"]}** · `{package["package_id"]}`', "",
        f'Prepared {utc(package["created_at"])} for {package["owner"]}.',
        f'Dataset `{package["dataset"]}` · Component `{package["component"]}`',
        *([f'{triage["severity"]} severity · {triage["failure_domain"]}'] if triage else []),
        "", "## Diagnosis", "", diagnosis["summary"], "",
        f'{diagnosis["confidence"]} confidence. Cited records ' + ", ".join(f"`{key}`" for key in diagnosis["evidence_ids"]) + ".",
        "", "## Proposed action", "", package["change"],
        "", "## Expected impact", "", package["impact"],
    ]
    for heading, key in (("Risks", "risks"), ("Validation approach", "validation")):
        lines.extend(["", f"## {heading}", "", *(f"- {item}" for item in package[key])])
    lines.extend(["", "## Rollback considerations", "", f'**Trigger** · {package["rollback_trigger"]}',
                  "", package["rollback"], "", "## Human review", "",
                  "A review decision is recorded separately. No remediation is applied."])
    if review := package["review"]:
        lines.extend(["", f'Reviewed {utc(review["reviewed_at"])}.'])
        for label, key in (("Reviewer", "reviewer"), ("Rationale", "rationale")):
            safe = review[key].replace(">", "&gt;").replace("<", "&lt;")
            lines.extend(["", f"{label}", "", *(f"    {line}" for line in safe.splitlines())])
    return "\n".join(lines) + "\n"


def write_examples(output_dir: Path, scenario: str, package: dict, trace: dict):
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / f"{scenario}-approval.json").write_text(json.dumps(package, indent=2) + "\n", encoding="utf-8")
    (output_dir / f"{scenario}-approval.md").write_text(approval_markdown(package), encoding="utf-8")
    (output_dir / f"{scenario}-trace.json").write_text(json.dumps(trace, indent=2) + "\n", encoding="utf-8")
