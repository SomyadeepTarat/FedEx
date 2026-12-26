"""Incident and detector state. A window decision and its alert commit together."""
import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from detective.remediation import build_package
from detective.triage import classify

SCHEMA = """
CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS decisions (
    end_at INTEGER PRIMARY KEY, window_json TEXT NOT NULL, score REAL,
    threshold REAL NOT NULL, abnormal INTEGER NOT NULL, healthy INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS incidents (
    id TEXT PRIMARY KEY, pipeline TEXT NOT NULL, anomaly_type TEXT NOT NULL,
    dataset TEXT NOT NULL, anchor INTEGER NOT NULL, confirmed INTEGER NOT NULL,
    opened INTEGER NOT NULL, recovered INTEGER, acknowledged INTEGER,
    status TEXT NOT NULL DEFAULT 'Investigating', attempts INTEGER NOT NULL DEFAULT 0,
    calls INTEGER NOT NULL DEFAULT 0, provider_retries INTEGER NOT NULL DEFAULT 0,
    investigation_started REAL, tokens_input INTEGER NOT NULL DEFAULT 0,
    tokens_output INTEGER NOT NULL DEFAULT 0, result TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS active_incident
ON incidents(pipeline, anomaly_type) WHERE recovered IS NULL;
CREATE TABLE IF NOT EXISTS timeline (
    id INTEGER PRIMARY KEY, incident TEXT NOT NULL REFERENCES incidents(id),
    created INTEGER NOT NULL, note TEXT NOT NULL, evidence TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS evidence (
    incident TEXT NOT NULL REFERENCES incidents(id), id TEXT NOT NULL, record TEXT NOT NULL,
    PRIMARY KEY(incident, id)
);
CREATE TABLE IF NOT EXISTS approval_packages (
    incident TEXT PRIMARY KEY REFERENCES incidents(id),
    package_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS approval_reviews (
    incident TEXT PRIMARY KEY REFERENCES approval_packages(incident),
    decision TEXT NOT NULL CHECK (decision IN ('approve', 'reject', 'send_back')),
    reviewer TEXT NOT NULL,
    rationale TEXT NOT NULL,
    reviewed_at INTEGER NOT NULL
);
"""


class Store:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path or os.getenv("INCIDENT_PATH", "/state/incidents.sqlite3"))

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.path, timeout=5)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA)
            conn.execute("BEGIN IMMEDIATE")
            review_schema = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='approval_reviews'"
            ).fetchone()["sql"]
            if "'send_back'" not in review_schema:
                conn.execute("ALTER TABLE approval_reviews RENAME TO previous_approval_reviews")
                conn.execute(SCHEMA[SCHEMA.index("CREATE TABLE IF NOT EXISTS approval_reviews"):])
                conn.execute("INSERT INTO approval_reviews SELECT * FROM previous_approval_reviews")
                conn.execute("DROP TABLE previous_approval_reviews")

    def set_metadata(self, key: str, value):
        with self.connect() as conn:
            conn.execute("INSERT OR REPLACE INTO metadata VALUES (?,?)", (key, json.dumps(value)))

    def metadata(self, key: str):
        with self.connect() as conn:
            row = conn.execute("SELECT value FROM metadata WHERE key=?", (key,)).fetchone()
        return json.loads(row["value"]) if row else None

    def query(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        with self.connect() as conn:
            return conn.execute(sql, params).fetchall()

    def execute(self, sql: str, params: tuple = ()):
        with self.connect() as conn:
            conn.execute(sql, params)

    def evidence(self, incident: str) -> dict:
        rows = self.query("SELECT id,record FROM evidence WHERE incident=?", (incident,))
        return {row["id"]: json.loads(row["record"]) for row in rows}

    def incident_signal(self, incident) -> list[dict]:
        rows = self.query("SELECT * FROM decisions WHERE end_at IN (?,?) ORDER BY end_at",
                          (incident["anchor"], incident["confirmed"]))
        return [{**json.loads(row["window_json"]), "score": row["score"], "threshold": row["threshold"]}
                for row in rows]

    def incident_triage(self, incident, diagnosis) -> dict:
        if diagnosis and "triage" in diagnosis:
            return diagnosis["triage"]
        return classify(self.incident_signal(incident), diagnosis["cause"] if diagnosis else "unknown")

    def record_check(self, incident: str, created: int, note: str, records: list[dict]):
        with self.connect() as conn:
            conn.executemany("INSERT OR IGNORE INTO evidence VALUES (?,?,?)",
                             [(incident, row["evidence_id"], json.dumps(row)) for row in records])
            conn.execute("INSERT INTO timeline (incident,created,note,evidence) VALUES (?,?,?,?)",
                         (incident, created, note, json.dumps([row["evidence_id"] for row in records])))


    def finish_investigation(self, incident, status: str, result: dict, evidence: dict, now: int):
        # A completed diagnosis and its package become visible in the same commit.
        package = build_package(incident, result, evidence, now) if status == "Diagnosed" else None
        incident_id = incident["id"]
        with self.connect() as conn:
            updated = conn.execute(
                "UPDATE incidents SET status=?, result=? WHERE id=? AND status='Investigating'",
                (status, json.dumps(result), incident_id),
            )
            if not updated.rowcount:
                return
            conn.execute("INSERT INTO timeline (incident,created,note,evidence) VALUES (?,?,?,?)",
                         (incident_id, now, f"{status} · {result['confidence']} evidence strength",
                          json.dumps(result["evidence_ids"])))
            if package:
                conn.execute("INSERT INTO approval_packages VALUES (?,?)", (incident_id, json.dumps(package)))
                conn.execute("INSERT INTO timeline (incident,created,note,evidence) VALUES (?,?,?,?)",
                             (incident_id, now, "Remediation package prepared for human review", "[]"))

    def approval_package(self, incident_id: str) -> dict | None:
        rows = self.query(
            """SELECT p.package_json, i.recovered, r.decision, r.reviewer, r.rationale, r.reviewed_at
               FROM approval_packages p JOIN incidents i ON i.id=p.incident
               LEFT JOIN approval_reviews r ON r.incident=p.incident WHERE p.incident=?""",
            (incident_id,),
        )
        if not rows:
            return None
        row = rows[0]
        decision = row["decision"]
        state = {"approve": "Approved", "reject": "Rejected", "send_back": "Sent back for revision"}.get(decision)
        if not state:
            state = "Closed after recovery" if row["recovered"] is not None else "Awaiting human approval"
        review = {key: row[key] for key in ("decision", "reviewer", "rationale", "reviewed_at")} if decision else None
        return {
            **json.loads(row["package_json"]), "approval_status": state,
            "review": review, "recovered_at": row["recovered"], "changes_applied": False,
        }

    def record_review(self, incident_id: str, decision: str, reviewer: str, rationale: str, now: int) -> bool:
        """Save a human's decision for an active package. First recorded decision wins."""
        reviewer, rationale = reviewer.strip(), rationale.strip()
        if decision not in ("approve", "reject", "send_back") or not 1 <= len(reviewer) <= 80 or not 1 <= len(rationale) <= 500:
            raise ValueError("Choose a decision and enter a reviewer name (1–80) and rationale (1–500).")
        with self.connect() as conn:
            added = conn.execute(
                """INSERT INTO approval_reviews
                   SELECT p.incident, ?, ?, ?, ? FROM approval_packages p JOIN incidents i ON i.id=p.incident
                   WHERE p.incident=? AND i.recovered IS NULL AND i.status='Diagnosed'
                   ON CONFLICT(incident) DO NOTHING""",
                (decision, reviewer, rationale, now, incident_id),
            )
            if added.rowcount:
                conn.execute("INSERT INTO timeline (incident,created,note,evidence) VALUES (?,?,?,?)",
                             (incident_id, now, "Human review recorded in the incident store", "[]"))
            return bool(added.rowcount)


def apply_window(store: Store, detector, row: dict, now: int):
    from detective.config import DATASET, PIPELINE

    end = row["observed_at"]
    threshold = detector.metadata["threshold"]
    window = detector.metadata["window_seconds"]
    with store.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        previous = conn.execute("SELECT * FROM decisions ORDER BY end_at DESC LIMIT 1").fetchone()
        if previous and previous["end_at"] >= end:
            return
        complete = row["complete"] and row["window_start"] == end - window and row["telemetry_at"] == end
        score = detector.score(row) if complete else None
        abnormal = score is not None and score >= threshold
        healthy = (score is not None and not abnormal and row["last_publish"] is not None
                   and row["freshness"] < window and row["orders"] > 0 and row["producer_healthy"])
        conn.execute("INSERT INTO decisions VALUES (?,?,?,?,?,?)",
                     (end, json.dumps(row), score, threshold, abnormal, healthy))
        if not previous or previous["end_at"] != end - window:
            return
        if abnormal and previous["abnormal"]:
            incident = f"orders-{previous['end_at']}"
            cursor = conn.execute(
                """INSERT OR IGNORE INTO incidents (id,pipeline,anomaly_type,dataset,anchor,confirmed,opened)
                   VALUES (?,?,'window_outlier',?,?,?,?)""",
                (incident, PIPELINE, DATASET, previous["end_at"], end, now),
            )
            if cursor.rowcount:
                conn.execute("INSERT INTO timeline (incident,created,note,evidence) VALUES (?,?,?,?)",
                             (incident, now, "Alert opened after two consecutive outliers", "[]"))
        elif healthy and previous["healthy"]:
            recovered = conn.execute(
                """UPDATE incidents SET recovered=? WHERE pipeline=? AND anomaly_type='window_outlier'
                   AND recovered IS NULL RETURNING id""", (end, PIPELINE),
            ).fetchone()
            if recovered:
                conn.execute("INSERT INTO timeline (incident,created,note,evidence) VALUES (?,?,?,?)",
                             (recovered["id"], end, "Recovered after two fresh, healthy windows", "[]"))
