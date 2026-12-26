"""Run against a disposable Compose database as the actual runtime identity."""
import os

import psycopg
import pytest

pytestmark = pytest.mark.skipif(os.getenv("RUN_PG_TESTS") != "1", reason="Requires disposable PostgreSQL")


def test_effective_grants_and_identity():
    with psycopg.connect() as conn:
        assert conn.execute("SELECT current_user").fetchone()[0] == "telemetry_reader"
        assert conn.execute("SHOW transaction_read_only").fetchone()[0] == "on"
        assert conn.execute("SHOW statement_timeout").fetchone()[0] == "2s"
        assert conn.execute("SELECT count(*) FROM telemetry.lineage").fetchone()[0] == 1
        for schema in ("raw", "analytics", "platform", "public"):
            assert conn.execute("SELECT has_schema_privilege(%s, 'USAGE,CREATE')", (schema,)).fetchone() == (False,)
        assert conn.execute("SELECT has_database_privilege(current_database(), 'CREATE,TEMP')").fetchone() == (False,)
        assert conn.execute("SELECT count(*) FROM pg_auth_members WHERE member=current_user::regrole").fetchone() == (0,)
        privileges = conn.execute(
            """SELECT rolcreaterole, rolcreatedb, rolsuper, rolreplication, rolbypassrls
               FROM pg_roles WHERE rolname=current_user"""
        ).fetchone()
        assert privileges == (False, False, False, False, False)
        views = conn.execute(
            """SELECT relname, has_table_privilege(c.oid,'SELECT'),
                      has_table_privilege(c.oid,'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
               FROM pg_class c JOIN pg_namespace n ON c.relnamespace=n.oid WHERE n.nspname='telemetry'"""
        ).fetchall()
        assert {view[0] for view in views} == {"lineage", "metric_windows", "job_runs", "schema_changes", "source_health", "quality_checks"}
        assert all(read and not write for _, read, write in views)


@pytest.mark.parametrize("statement", [
    "SELECT * FROM raw.orders",
    "SELECT * FROM platform.state",
    "UPDATE platform.state SET fault='stall'",
    "INSERT INTO platform.ticks (occurred_at,orders) VALUES (0,0)",
    "DELETE FROM platform.runs",
    "ALTER TABLE raw.orders ADD COLUMN forbidden integer",
    "CREATE TABLE telemetry.forbidden (id integer)",
    "CREATE TEMP TABLE forbidden (id integer)",
    "SET ROLE platform_simulator",
])
def test_reader_denied_even_in_read_write_transaction(statement):
    with psycopg.connect(autocommit=True) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with conn.transaction(force_rollback=True):
                conn.execute("SET TRANSACTION READ WRITE")
                conn.execute(statement)
