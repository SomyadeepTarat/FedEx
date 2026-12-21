"""Incident and detector state. A window decision and its alert commit together."""
import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path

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

    def record_check(self, incident: str, created: int, note: str, records: list[dict]):
        with self.connect() as conn:
            conn.executemany("INSERT OR IGNORE INTO evidence VALUES (?,?,?)",
                             [(incident, row["evidence_id"], json.dumps(row)) for row in records])
            conn.execute("INSERT INTO timeline (incident,created,note,evidence) VALUES (?,?,?,?)",
                         (incident, created, note, json.dumps([row["evidence_id"] for row in records])))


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
