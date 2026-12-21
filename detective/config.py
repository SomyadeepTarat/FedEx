import os

PIPELINE = "orders"
DATASET = "analytics.hourly_revenue"
UPSTREAM = "raw.orders"
JOB = "aggregate_revenue"
SOURCE = "order_producer"


def cadence() -> tuple[int, int]:
    default = "5" if os.getenv("DEMO_MODE", "1") == "1" else "60"
    window = int(os.getenv("WINDOW_SECONDS") or default)
    job = int(os.getenv("JOB_SECONDS") or window)
    if not 2 <= window <= 300 or not 1 <= job <= window:
        raise ValueError("Use 2–300 second windows and a job interval from 1 second through the window length.")
    return window, job
