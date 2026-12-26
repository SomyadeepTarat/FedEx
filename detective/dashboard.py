"""Streamlit dashboard for incident evidence and human review in SQLite."""
import json
import time
from datetime import datetime, timezone
from urllib.parse import urlencode

import pandas as pd
import streamlit as st

from detective.config import DATASET, cadence
from detective.reporting import approval_markdown, incident_trace
from detective.store import Store
from detective.telemetry import observation

st.set_page_config(page_title="Pipeline Detective", page_icon="🔎", layout="wide")
st.markdown(
    """<style>
    .block-container { max-width: 1170px; padding-top: 2.4rem; }
    [data-testid="stMetric"] { border: 1px solid #344651; padding: 0.9rem 1rem; border-radius: 10px; }
    [data-testid="stHeader"] { background: transparent; }
    </style>""", unsafe_allow_html=True,
)
window_seconds, job_seconds = cadence()
store = Store()

SOURCES = {
    "get_lineage": "Pipeline lineage", "get_metric_windows": "Metric windows", "get_job_runs": "Job runs",
    "get_schema_changes": "Input schema", "get_source_health": "Producer health",
}


def utc(value):
    return datetime.fromtimestamp(value, timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC") if value is not None else "Unavailable"


def evidence_link(incident_id, key):
    return f"[`{key}`](?{urlencode({'incident': incident_id, 'record': key})})"


def approval_panel(incident, diagnosis):
    incident_id = incident["id"]
    package = store.approval_package(incident_id)
    st.markdown("#### Remediation approval")
    if not package:
        if diagnosis["confidence"] == "High":
            st.info("This incident predates remediation packages.")
        else:
            st.info("Review blocked until the diagnosis has high-confidence evidence. See the open checks above.")
        st.write(diagnosis["action"])
        st.write(f'**Verify recovery** · {diagnosis["verify"]}')
        return

    state = package["approval_status"]
    st.write(f"**{state}**")
    st.caption(f'Package {package["package_id"]} · Prepared {utc(package["created_at"])}')
    st.markdown(f'**{package["title"]}**')
    st.write(package["change"])
    st.caption(f'Suggested owner · {package["owner"]}')
    st.markdown("**Expected impact**")
    st.write(package["impact"])
    for label, key in (("Risks", "risks"), ("Validation approach", "validation")):
        st.markdown(f"**{label}**\n\n" + "\n".join(f"- {item}" for item in package[key]))
    st.markdown("**Rollback considerations**")
    st.write(f'**Trigger** · {package["rollback_trigger"]}')
    st.write(package["rollback"])
    st.caption("Review records the decision only. No remediation is applied.")

    if review := package["review"]:
        st.caption(f'Review recorded {utc(review["reviewed_at"])}')
        st.text(f'Reviewer: {review["reviewer"]}')
        st.text(f'Rationale: {review["rationale"]}')
        if review["decision"] == "send_back":
            st.info("The reviewer requested a revised package. This version is closed.")
    elif state == "Awaiting human approval":
        choices = {
            "Approve recommendation": "approve",
            "Reject recommendation": "reject",
            "Send back for revision": "send_back",
        }
        with st.form(f"review-{incident_id}"):
            choice = st.radio("Decision", list(choices), index=None)
            reviewer = st.text_input("Reviewer name", max_chars=80)
            rationale = st.text_area("Decision rationale", max_chars=500)
            submitted = st.form_submit_button("Record human decision")
        if submitted:
            try:
                if store.record_review(incident_id, choices.get(choice), reviewer, rationale, int(time.time())):
                    st.rerun()
                st.warning("Review closed. Reload the package to see its latest status.")
            except ValueError as error:
                st.warning(str(error))

    st.download_button(
        "Download approval package (JSON)", json.dumps(package, indent=2),
        file_name=f"{incident_id}-approval.json", mime="application/json",
        on_click="ignore", key=f"download-{incident_id}",
    )
    st.download_button(
        "Download readable approval (Markdown)", approval_markdown(package),
        file_name=f"{incident_id}-approval.md", mime="text/markdown",
        on_click="ignore", key=f"readable-{incident_id}",
    )


def incident_details(incident, telemetry):
    incident_id = incident["id"]
    result = json.loads(incident["result"]) if incident["result"] else None
    decision = store.query("SELECT * FROM decisions WHERE end_at=?", (incident["anchor"],))[0]
    anchor = json.loads(decision["window_json"])
    st.subheader(incident["dataset"])
    st.write(f'**{incident["status"]}** · {incident_id} · {telemetry}')
    st.caption(f'Opened {utc(incident["opened"])} · First anomalous window {utc(anchor["window_start"])} – {utc(incident["anchor"])}')
    st.write(f'`{decision["score"]:.4f}` anomaly score · `{decision["threshold"]:.4f}` threshold')
    st.write(f'{anchor["orders"]} orders · {anchor["failures"]} failed runs · {anchor["freshness"]}s freshness delay at detection')
    st.write(f'Last successful refresh at detection · {utc(anchor["last_publish"])}')
    triage = store.incident_triage(incident, result)
    st.write(f'**Severity {triage["severity"]}** · {triage["failure_domain"]}')
    st.caption(triage["severity_reason"])
    if incident["recovered"] is not None:
        st.success(f'Recovered · {utc(incident["recovered"])}')
    else:
        st.caption("Recovery pending")
    if incident["acknowledged"] is not None:
        st.caption(f'Acknowledged · {utc(incident["acknowledged"])}')
    elif st.button("Acknowledge alert", key=f"ack-{incident_id}"):
        store.execute("UPDATE incidents SET acknowledged=? WHERE id=? AND acknowledged IS NULL", (int(time.time()), incident_id))
        st.rerun(scope="fragment")

    if result:
        st.markdown("#### Diagnosis")
        st.write(f'**{result["confidence"]} confidence** · {result["component"] if result["component"] != "unknown" else "Component unresolved"}')
        st.write(result["what"])
        st.write(result["why"])
        if result["criteria"]:
            st.markdown("\n".join(f"- {item}" for item in result["criteria"]))
        if result["missing"]:
            st.warning("Open checks\n\n" + "\n".join(f"- {item}" for item in result["missing"]))
        if result["evidence_ids"]:
            st.markdown("**Citations** · " + " · ".join(evidence_link(incident_id, key) for key in result["evidence_ids"]))
        st.caption(f'{result["model"]} · {result["duration_seconds"]:.2f}s · {incident["calls"]} tool calls · '
                   f'{incident["tokens_input"]} input / {incident["tokens_output"]} output tokens')
        approval_panel(incident, result)

    records = store.evidence(incident_id)
    record_id = st.query_params.get("record")
    if record_id in records:
        row = records[record_id]
        st.markdown("#### Cited record")
        st.info(f'{utc(row.get("observed_at", incident["opened"]))} · {SOURCES[row["tool"]]} · {observation(row)}')
        st.json(row, expanded=True)
    with st.expander("Investigation timeline", expanded=not result):
        for event in store.query("SELECT * FROM timeline WHERE incident=? ORDER BY id", (incident_id,)):
            st.write(f'{utc(event["created"])} · {event["note"]}')
            if keys := json.loads(event["evidence"]):
                st.markdown(" · ".join(evidence_link(incident_id, key) for key in keys[:12]))
        if result:
            st.download_button("Download investigation trace (JSON)", json.dumps(incident_trace(store, incident), indent=2),
                               file_name=f"{incident_id}-trace.json", mime="application/json",
                               on_click="ignore", key=f"trace-{incident_id}")
    if records:
        with st.expander(f"Evidence records ({len(records)})"):
            for key, row in records.items():
                st.markdown(f'{evidence_link(incident_id, key)} · {utc(row.get("observed_at", incident["opened"]))} · {SOURCES[row["tool"]]}')
                st.write(observation(row))


st.title("Pipeline Detective")
st.caption(f"{DATASET} · {window_seconds}s telemetry windows · {job_seconds}s aggregation interval")


@st.fragment(run_every="1s" if window_seconds <= 10 else "5s")
def live():
    if not store.path.exists() or not (model := store.metadata("model")):
        st.info("Waiting for the detector to finish training.")
        return
    decisions = store.query("SELECT * FROM decisions ORDER BY end_at DESC LIMIT 40")
    scored = [row for row in decisions if row["score"] is not None]
    latest = json.loads(decisions[0]["window_json"]) if decisions else {}
    now = int(time.time())
    monitoring = bool(latest and latest.get("telemetry_at") and decisions[0]["score"] is not None
                      and now - latest["telemetry_at"] <= 2 * window_seconds
                      and store.metadata("telemetry_available"))
    telemetry = "Telemetry current" if monitoring else "Monitoring degraded"
    incidents = store.query("SELECT * FROM incidents ORDER BY anchor DESC LIMIT 30")
    refresh = latest.get("last_publish")
    health = ("Unknown" if not monitoring else "Stale" if refresh is None or latest["freshness"] >= window_seconds
              else "Fresh · low input" if not latest["orders"] else "Fresh")
    columns = st.columns(4)
    columns[0].metric("Dataset health", health)
    columns[1].metric("Source orders", latest.get("orders", "—") if monitoring else "—")
    columns[2].metric("Freshness delay", f"{max(0, now - refresh)}s" if refresh is not None and monitoring else "—")
    columns[3].metric("Investigation queue", sum(item["status"] == "Investigating" for item in incidents))
    last_scored = utc(scored[0]["end_at"]) if scored else "Unavailable"
    last_window = utc(decisions[0]["end_at"]) if decisions else "Unavailable"
    st.caption(f'{telemetry} · Isolation Forest + failure-count guard ready · Last finalized window {last_window} · Last scored {last_scored}')
    st.caption(f'Last successful publication · {utc(refresh)}')
    if scored:
        st.subheader("Signals")
        frame = pd.DataFrame(
            [{"Window end": datetime.fromtimestamp(row["end_at"], timezone.utc),
              "Orders": values["orders"] if row["score"] is not None else None,
              "Freshness (s)": values["freshness"] if row["score"] is not None else None}
             for row in reversed(decisions) for values in [json.loads(row["window_json"])]]
        )
        left, right = st.columns(2)
        left.line_chart(frame, x="Window end", y="Orders", color="#27c4ae", height=175)
        right.line_chart(frame, x="Window end", y="Freshness (s)", color="#f3ad5c", height=175)
        raw = json.loads(scored[0]["window_json"])
        ranges = model["healthy_ranges"]
        st.caption(f'Latest score {scored[0]["score"]:.4f} / {scored[0]["threshold"]:.4f} threshold · '
                   f'{raw["orders"]} orders, {raw["failures"]} failed runs, {raw["freshness"]}s freshness · '
                   f'Healthy training ranges {ranges["orders"][0]}–{ranges["orders"][1]} orders, '
                   f'{ranges["failures"][0]}–{ranges["failures"][1]} failures, '
                   f'{ranges["freshness"][0]}–{ranges["freshness"][1]}s freshness')
        recent = [json.loads(row["window_json"]) for row in scored if row["healthy"]]
        if recent:
            recent_ranges = [
                f'{min(row[key] for row in recent)}–{max(row[key] for row in recent)} {unit}'
                for key, unit in (("orders", "orders"), ("failures", "failures"), ("freshness", "seconds since publication"))
            ]
            st.caption(f'Recent healthy range ({len(recent)} windows) · ' + ", ".join(recent_ranges))

    st.divider()
    st.subheader("Incident alerts")
    if not incidents:
        st.write("No alerts.")
        return
    list_column, detail_column = st.columns([1, 2], gap="large")
    selected_id = st.query_params.get("incident")
    selected = next((row for row in incidents if row["id"] == selected_id), None)
    if not selected and selected_id and len(selected_id) <= 64:
        archived = store.query("SELECT * FROM incidents WHERE id=?", (selected_id,))
        selected = archived[0] if archived else None
    selected = selected if selected else incidents[0]
    with list_column:
        for incident in incidents:
            flags = "Recovered" if incident["recovered"] is not None else "Open"
            query = urlencode({"incident": incident["id"]})
            st.markdown(f'[{utc(incident["opened"])}](?{query})  \n{incident["status"]} · {flags}')
    with detail_column:
        incident_details(selected, telemetry)


live()
