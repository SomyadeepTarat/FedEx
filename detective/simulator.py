"""Write access and fault control are available only in the simulator service."""
import argparse
import logging
import os
import random
import time

import psycopg
from psycopg.rows import dict_row

from detective.config import cadence
from detective.workload import order_volume

log = logging.getLogger(__name__)


def set_fault(conn, mode: str, now: int) -> None:
    with conn.transaction():
        state = conn.execute("SELECT * FROM platform.state FOR UPDATE").fetchone()
        if state["fault"] == "quality" and mode not in ("quality", "healthy"):
            raise ValueError("Reset the quality scenario with healthy before selecting another fault.")
        old_renamed = state["fault"] in ("schema", "missing")
        renamed = mode in ("schema", "missing")
        if old_renamed != renamed:
            if renamed:
                conn.execute("ALTER TABLE raw.orders RENAME COLUMN amount_cents TO total_cents")
            else:
                conn.execute("ALTER TABLE raw.orders RENAME COLUMN total_cents TO amount_cents")
            version = state["schema_version"] + 1
            conn.execute(
                "INSERT INTO platform.schemas VALUES (%s, %s, %s, %s, %s)",
                (f"schema:{version}", now, version, "total_cents" if renamed else "amount_cents", mode != "missing"),
            )
            conn.execute("UPDATE platform.state SET schema_version=%s", (version,))
        if state["fault"] == "quality" and mode == "healthy":
            # Reset only the simulated invalid inputs; the investigation role cannot touch this table.
            conn.execute("DELETE FROM raw.orders WHERE id > %s AND amount_cents < 0", (state["last_order_id"],))
        conn.execute("UPDATE platform.state SET fault=%s", (mode,))


def aggregate(conn, state: dict, now: int) -> int | None:
    since = state["last_order_id"]
    count = conn.execute("SELECT count(*) AS n FROM raw.orders WHERE id > %s", (since,)).fetchone()["n"]
    status, error, published = "waiting", None, state["last_publish"]
    invalid = 0
    if count:
        try:
            with conn.transaction():
                invalid = conn.execute(
                    "SELECT count(*) AS n FROM raw.orders WHERE id > %s AND amount_cents < 0", (since,),
                ).fetchone()["n"]
                if not invalid:
                    publish_revenue(conn, since, now)
        except psycopg.errors.UndefinedColumn:
            status, error = "failed", "missing_field"
        else:
            if invalid:
                status, error = "failed", "invalid_amounts"
            else:
                status, published = "published", now
    conn.execute(
        "INSERT INTO platform.runs VALUES (%s, %s, %s, %s, %s, %s, %s)",
        (f"run:{now}", now, now, status, count, state["schema_version"], error),
    )
    if invalid:
        conn.execute("INSERT INTO platform.quality_checks VALUES (%s,%s,%s,%s)",
                     (f"quality:{now}", now, f"run:{now}", invalid))
    return published


def publish_revenue(conn, since: int, now: int):
    conn.execute(
        """INSERT INTO analytics.hourly_revenue
           SELECT created_at / 3600 * 3600, sum(amount_cents), count(*)
           FROM raw.orders WHERE id > %s GROUP BY 1
           ON CONFLICT (hour_start) DO UPDATE SET
           total_cents = hourly_revenue.total_cents + excluded.total_cents,
           order_count = hourly_revenue.order_count + excluded.order_count""",
        (since,),
    )
    conn.execute(
        "UPDATE platform.state SET last_order_id=(SELECT max(id) FROM raw.orders), last_publish=%s", (now,),
    )


def tick(conn, now: int, window: int, job: int, seed: int) -> None:
    """One atomic producer/aggregation tick. Skipped ticks are visible as incomplete windows."""
    with conn.transaction():
        state = conn.execute("SELECT * FROM platform.state FOR UPDATE").fetchone()
        previous = state["telemetry_at"]
        if previous is not None and now <= previous:
            return
        if previous is None:
            conn.execute(
                "INSERT INTO platform.schemas VALUES ('schema:1', %s, 1, 'amount_cents', true) ON CONFLICT DO NOTHING",
                (now,),
            )
        window_index, position = divmod(now - 1, window)
        volume = order_volume(seed, window_index, window)
        count = (position + 1) * volume // window - position * volume // window
        source_at = state["producer_at"]
        if state["fault"] == "stall":
            count = 0
        else:
            source_at = now
            if window_index % 67 == seed % 67:
                count = 0
        field_query = (
            "INSERT INTO raw.orders (created_at, total_cents) VALUES (%s, %s)"
            if state["fault"] in ("schema", "missing")
            else "INSERT INTO raw.orders (created_at, amount_cents) VALUES (%s, %s)"
        )
        amounts = random.Random(f"{seed}:{now}:amount")
        if count:
            with conn.cursor() as cursor:
                values = [(now, amounts.randint(100, 25_000)) for _ in range(count)]
                if state["fault"] == "quality":
                    values[0] = (now, -values[0][1])
                cursor.executemany(field_query, values)
        published = aggregate(conn, state, now) if now % job == 0 else state["last_publish"]
        conn.execute("INSERT INTO platform.ticks VALUES (%s,%s,%s,%s)", (now, count, source_at, published))
        conn.execute("UPDATE platform.state SET producer_at=%s, telemetry_at=%s", (source_at, now))
        last_end = (previous if previous is not None else now - 1) // window * window
        # Older outages already manifest as a timestamp gap. Bound catch-up work.
        last_end = max(last_end, (now // window - 30) * window)
        for end in range(last_end + window, now + 1, window):
            finalize_window(conn, end, window)


def finalize_window(conn, end: int, window: int) -> None:
    start = end - window
    signals = conn.execute(
        """SELECT count(*) AS ticks, coalesce(sum(orders), 0) AS orders
           FROM platform.ticks WHERE occurred_at > %s AND occurred_at <= %s""",
        (start, end),
    ).fetchone()
    last = conn.execute(
        """SELECT occurred_at, producer_at, last_publish FROM platform.ticks
           WHERE occurred_at <= %s ORDER BY occurred_at DESC LIMIT 1""",
        (end,),
    ).fetchone()
    failures = conn.execute(
        "SELECT count(*) AS n FROM platform.runs WHERE observed_at > %s AND observed_at <= %s AND status='failed'",
        (start, end),
    ).fetchone()["n"]
    refresh = last["last_publish"] if last else None
    conn.execute(
        "INSERT INTO platform.windows VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (f"window:{end}", end, start, signals["orders"], failures,
         min(end - refresh, 2_147_483_647) if refresh is not None else window * 3,
         last["producer_at"] if last else None, last["occurred_at"] if last else None,
         refresh, signals["ticks"] == window),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fault", nargs="?", choices=("healthy", "schema", "stall", "missing", "quality"))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    window, job = cadence()
    seed = int(os.getenv("TRAFFIC_SEED", "42"))
    with psycopg.connect(autocommit=True, row_factory=dict_row) as conn:
        if args.fault:
            set_fault(conn, args.fault, int(time.time()))
            print(f"Simulator mode set to {args.fault}")
            return
        log.info("Generating orders with %ss windows, %ss jobs and traffic seed %s", window, job, seed)
        while True:
            now = int(time.time())
            tick(conn, now, window, job, seed)
            time.sleep(max(0.01, now + 1 - time.time()))


if __name__ == "__main__":
    main()
