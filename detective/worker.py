"""Keep detector polling independent of provider latency."""
import asyncio
import fcntl
import logging
import threading
import time

import joblib
import psycopg

from detective.config import cadence
from detective.detection import fit
from detective.investigation import investigate, provider
from detective.store import Store, apply_window
from detective.telemetry import window_batch

log = logging.getLogger(__name__)


def investigation_loop(store: Store, window: int):
    while True:
        incidents = store.query("SELECT * FROM incidents WHERE status='Investigating' ORDER BY opened LIMIT 1")
        if incidents:
            asyncio.run(investigate(store, incidents[0], window, provider()))
        else:
            time.sleep(0.5)


def main():
    logging.basicConfig(level=logging.INFO)
    window, job = cadence()
    store = Store()
    store.initialize()
    with store.path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        detector = fit(window, job)
        metadata = store.metadata("model")
        if metadata and (metadata["window_seconds"], metadata["job_seconds"]) != (window, job):
            raise SystemExit("Cadence changed. Start a new Compose project with fresh platform and incident volumes.")
        temp_path = store.path.parent / f"model-{window}s-{job}s.tmp"
        joblib.dump(detector, temp_path)
        temp_path.replace(temp_path.with_suffix(".joblib"))
        store.set_metadata("model", detector.metadata)
        investigator = threading.Thread(target=investigation_loop, args=(store, window), daemon=True)
        investigator.start()
        log.info("Detector ready (%ss windows, threshold %.5f)", window, detector.metadata["threshold"])
        while investigator.is_alive():
            cursor = store.query("SELECT max(end_at) AS marker FROM decisions")[0]["marker"]
            try:
                now = int(time.time())
                for row in window_batch(cursor if cursor is not None else now - 3 * window):
                    apply_window(store, detector, row, now)
            except psycopg.Error:
                log.warning("Telemetry unavailable. Retrying the read.")
                store.set_metadata("telemetry_available", False)
            else:
                store.set_metadata("telemetry_available", True)
            time.sleep(0.5)
        raise RuntimeError("Investigation worker stopped unexpectedly")


if __name__ == "__main__":
    main()
