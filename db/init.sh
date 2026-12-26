#!/usr/bin/env bash
set -euo pipefail

psql -X -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v platform_password="$PLATFORM_PASSWORD" -v telemetry_password="$TELEMETRY_PASSWORD" <<'SQL'
CREATE ROLE platform_simulator LOGIN NOINHERIT PASSWORD :'platform_password';
CREATE ROLE telemetry_reader LOGIN NOINHERIT PASSWORD :'telemetry_password';
ALTER ROLE telemetry_reader SET default_transaction_read_only = on;
ALTER ROLE telemetry_reader SET statement_timeout = '2s';
REVOKE ALL ON DATABASE pipeline FROM PUBLIC;
GRANT CONNECT ON DATABASE pipeline TO platform_simulator, telemetry_reader;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
CREATE SCHEMA raw AUTHORIZATION platform_simulator;
CREATE SCHEMA analytics AUTHORIZATION platform_simulator;
CREATE SCHEMA platform AUTHORIZATION platform_simulator;
CREATE SCHEMA telemetry AUTHORIZATION platform_simulator;

SET ROLE platform_simulator;
ALTER DEFAULT PRIVILEGES REVOKE ALL ON TABLES FROM PUBLIC;
ALTER DEFAULT PRIVILEGES REVOKE ALL ON SEQUENCES FROM PUBLIC;
ALTER DEFAULT PRIVILEGES REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;

CREATE TABLE raw.orders (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at bigint NOT NULL,
    amount_cents integer NOT NULL
);
CREATE TABLE analytics.hourly_revenue (
    hour_start bigint PRIMARY KEY,
    total_cents bigint NOT NULL,
    order_count bigint NOT NULL
);
CREATE TABLE platform.state (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    fault text NOT NULL DEFAULT 'healthy' CHECK (fault IN ('healthy','schema','stall','missing','quality')),
    schema_version integer NOT NULL DEFAULT 1,
    producer_at bigint,
    telemetry_at bigint,
    last_publish bigint,
    last_order_id bigint NOT NULL DEFAULT 0
);
INSERT INTO platform.state DEFAULT VALUES;
CREATE TABLE platform.ticks (
    occurred_at bigint PRIMARY KEY,
    orders integer NOT NULL,
    producer_at bigint,
    last_publish bigint
);
CREATE TABLE platform.runs (
    evidence_id text PRIMARY KEY,
    observed_at bigint NOT NULL,
    started_at bigint NOT NULL,
    status text NOT NULL CHECK (status IN ('published','failed','waiting')),
    input_count integer NOT NULL,
    schema_version integer NOT NULL,
    error_code text CHECK (error_code IN ('missing_field','invalid_amounts'))
);
CREATE TABLE platform.quality_checks (
    evidence_id text PRIMARY KEY,
    observed_at bigint NOT NULL,
    run_id text NOT NULL REFERENCES platform.runs(evidence_id),
    invalid_count integer NOT NULL CHECK (invalid_count > 0)
);
CREATE TABLE platform.schemas (
    evidence_id text PRIMARY KEY,
    observed_at bigint NOT NULL,
    version integer NOT NULL,
    amount_field text NOT NULL CHECK (amount_field IN ('amount_cents','total_cents')),
    visible boolean NOT NULL
);
CREATE TABLE platform.windows (
    evidence_id text PRIMARY KEY,
    observed_at bigint UNIQUE NOT NULL,
    window_start bigint NOT NULL,
    orders integer NOT NULL,
    failures integer NOT NULL,
    freshness integer NOT NULL,
    producer_at bigint,
    telemetry_at bigint,
    last_publish bigint,
    complete boolean NOT NULL
);

CREATE VIEW telemetry.lineage AS
SELECT 'lineage:orders'::text AS evidence_id, 'orders'::text AS pipeline_id,
       'analytics.hourly_revenue'::text AS dataset_id, 'aggregate_revenue'::text AS job_id,
       'raw.orders'::text AS upstream_dataset, 'order_producer'::text AS source_id;

CREATE VIEW telemetry.metric_windows AS
SELECT evidence_id, observed_at, window_start, orders, failures, freshness, complete,
       telemetry_at, last_publish, 'orders'::text AS pipeline_id,
       'order_producer'::text AS source_id,
       coalesce(producer_at > observed_at - (observed_at - window_start), false) AS producer_healthy
FROM platform.windows;

CREATE VIEW telemetry.job_runs AS
SELECT evidence_id, observed_at, started_at, status, input_count, schema_version, error_code,
       CASE WHEN error_code = 'missing_field' THEN 'amount_cents' END AS missing_field,
       CASE error_code WHEN 'missing_field' THEN 'Aggregation could not read amount_cents'
                       WHEN 'invalid_amounts' THEN 'Aggregation rejected invalid order amounts' END AS error_summary,
       'aggregate_revenue'::text AS job_id, 'analytics.hourly_revenue'::text AS dataset_id,
       'raw.orders'::text AS upstream_dataset
FROM platform.runs;

CREATE VIEW telemetry.quality_checks AS
SELECT evidence_id, observed_at, run_id, invalid_count, 'nonnegative_amount_cents'::text AS check_code,
       'raw.orders'::text AS dataset_id
FROM platform.quality_checks;

CREATE VIEW telemetry.schema_changes AS
SELECT evidence_id, observed_at, version, amount_field, 'integer'::text AS field_type,
       'raw.orders'::text AS dataset_id
FROM platform.schemas WHERE visible;

CREATE VIEW telemetry.source_health AS
SELECT 'source:' || observed_at AS evidence_id, observed_at, producer_at,
       orders, coalesce(producer_at <= window_start, true) AS heartbeat_expired,
       'order_producer'::text AS source_id
FROM platform.windows WHERE complete;

GRANT USAGE ON SCHEMA telemetry TO telemetry_reader;
GRANT SELECT ON telemetry.lineage, telemetry.metric_windows, telemetry.job_runs,
  telemetry.schema_changes, telemetry.source_health, telemetry.quality_checks TO telemetry_reader;
SQL
