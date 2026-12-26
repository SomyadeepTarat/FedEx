"""The investigator can query only these fixed views and incident entities."""
from dataclasses import dataclass

import psycopg
from psycopg.rows import dict_row

from detective.config import DATASET, JOB, PIPELINE, SOURCE, UPSTREAM


@dataclass(frozen=True)
class Tool:
    entity_key: str
    entity: str
    description: str
    query: str


TOOLS = {
    "get_lineage": Tool("dataset_id", DATASET, "Trace a dataset to its job, upstream dataset and producer.",
                        "SELECT * FROM telemetry.lineage WHERE dataset_id = %s"),
    "get_metric_windows": Tool("pipeline_id", PIPELINE, "Read complete windows and source order counts.",
                               """SELECT * FROM telemetry.metric_windows WHERE pipeline_id = %s AND complete
                                  AND observed_at BETWEEN %s AND %s ORDER BY observed_at DESC LIMIT 12"""),
    "get_job_runs": Tool("job_id", JOB, "Inspect published, failed or waiting runs and structured errors.",
                        """SELECT * FROM telemetry.job_runs WHERE job_id = %s
                           AND observed_at BETWEEN %s AND %s ORDER BY observed_at DESC LIMIT 12"""),
    "get_schema_changes": Tool("dataset_id", UPSTREAM, "Inspect versioned field metadata of the raw input.",
                               """SELECT * FROM telemetry.schema_changes WHERE dataset_id = %s
                                  AND observed_at BETWEEN %s AND %s ORDER BY observed_at DESC LIMIT 12"""),
    "get_source_health": Tool("source_id", SOURCE, "Inspect producer heartbeat expiry and historical input counts.",
                              """SELECT * FROM telemetry.source_health WHERE source_id = %s
                                 AND observed_at BETWEEN %s AND %s ORDER BY observed_at DESC LIMIT 12"""),
    "get_quality_checks": Tool("dataset_id", UPSTREAM, "Inspect aggregate data-quality check results and their run IDs.",
                               """SELECT * FROM telemetry.quality_checks WHERE dataset_id = %s
                                  AND observed_at BETWEEN %s AND %s ORDER BY observed_at DESC LIMIT 12"""),
}


def object_schema(properties: dict) -> dict:
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


def tool_definitions() -> list[dict]:
    definitions = []
    for name, tool in TOOLS.items():
        properties = {tool.entity_key: {"type": "string"}}
        if name != "get_lineage":
            properties.update(start={"type": "integer"}, end={"type": "integer"})
        definitions.append(dict(type="function", name=name, description=tool.description, strict=True,
                                parameters=object_schema(properties)))
    return definitions


@dataclass(frozen=True)
class Scope:
    anchor: int
    confirmed: int
    window: int

    @property
    def start(self) -> int:
        return self.anchor - 4 * self.window

    @property
    def causal_start(self) -> int:
        return self.anchor - 2 * self.window


def validate_arguments(name: str, args: dict, scope: Scope) -> tuple:
    tool = TOOLS.get(name)
    if not tool or type(args) is not dict or args.get(tool.entity_key) != tool.entity:
        raise ValueError("Tool or entity is outside the incident scope")
    if name == "get_lineage" and set(args) == {tool.entity_key}:
        return (tool.entity,)
    if name != "get_lineage" and set(args) == {tool.entity_key, "start", "end"}:
        start, end = args["start"], args["end"]
        if type(start) is int and type(end) is int and scope.start <= start <= end <= scope.confirmed:
            return tool.entity, start, end
    raise ValueError("Invalid tool arguments or time bounds")


def window_batch(after: int, pipeline: str = PIPELINE) -> list[dict]:
    with psycopg.connect(connect_timeout=2, row_factory=dict_row) as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        conn.execute("SET LOCAL statement_timeout = '1500ms'")
        return conn.execute(
            """SELECT * FROM telemetry.metric_windows WHERE pipeline_id=%s AND observed_at>%s
               ORDER BY observed_at LIMIT 100""", (pipeline, after),
        ).fetchall()


async def read_records(name: str, params: tuple) -> list[dict]:
    async with await psycopg.AsyncConnection.connect(connect_timeout=2, row_factory=dict_row) as conn:
        await conn.execute("SET TRANSACTION READ ONLY")
        await conn.execute("SET LOCAL statement_timeout = '1500ms'")
        cursor = await conn.execute(TOOLS[name].query, params)
        return await cursor.fetchall()


def belongs(record: dict, scope: Scope) -> bool:
    tool = TOOLS.get(record.get("tool"))
    if not tool or record.get(tool.entity_key) != tool.entity:
        return False
    if record["tool"] == "get_lineage":
        return record.get("pipeline_id") == PIPELINE
    observed = record.get("observed_at")
    if type(observed) is not int or not scope.start <= observed <= scope.confirmed:
        return False
    return record["tool"] != "get_job_runs" or (
        record.get("dataset_id") == DATASET and record.get("upstream_dataset") == UPSTREAM
    )


def observation(row: dict) -> str:
    match row["tool"]:
        case "get_lineage":
            return f"{SOURCE} → {UPSTREAM} → {JOB} → {DATASET}"
        case "get_metric_windows":
            return f'{row["orders"]} orders, {row["failures"]} failed runs, {row["freshness"]}s since publication'
        case "get_job_runs":
            if row["status"] == "failed":
                return f'Run failed on schema v{row["schema_version"]} with {row["input_count"]} pending orders. {row["error_summary"]}.'
            if row["status"] == "waiting":
                return "Run waited for new input and skipped publication."
            return f'Run published after reading {row["input_count"]} orders.'
        case "get_schema_changes":
            return f'Schema v{row["version"]} exposes {row["amount_field"]} ({row["field_type"]}).'
        case "get_source_health":
            heartbeat = "expired" if row["heartbeat_expired"] else "current"
            return f'Producer heartbeat {heartbeat}. {row["orders"]} orders arrived in this window.'
        case "get_quality_checks":
            return f'{row["invalid_count"]} pending orders failed the nonnegative amount check during {row["run_id"]}.'
    raise ValueError("Unknown evidence type")
