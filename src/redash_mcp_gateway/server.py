"""MCP server: exposes Redash to an LLM through a safe, audited interface.

Tools      list_tables, describe_table, list_saved_queries, run_saved_query, run_sql
Resources  schema://tables, schema://tables/{table}
Prompts    daily_report, funnel_analysis, investigate_metric
"""

from __future__ import annotations

import time
from typing import Any

from mcp.server.fastmcp import FastMCP
from pydantic import Field

from .audit import write_audit
from .config import Settings
from .pii import mask_rows
from .redash_client import QueryResult, RedashClient, RedashError
from .sql_guard import UnsafeSQLError, guard_sql

mcp = FastMCP(
    "redash-mcp-gateway",
    log_level="WARNING",
    instructions=(
        "Read-only access to the company analytics database through Redash. "
        "Before writing SQL, call list_tables / describe_table. Prefer a saved query "
        "(list_saved_queries) when one already answers the question. Personal data is "
        "masked automatically; never try to reconstruct it."
    ),
)

_settings: Settings | None = None
_client: RedashClient | None = None


def settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings.from_env()
    return _settings


def client() -> RedashClient:
    global _client
    if _client is None:
        s = settings()
        _client = RedashClient(s.redash_url, s.api_key, timeout_s=s.query_timeout_s)
    return _client


def configure(s: Settings, c: RedashClient) -> None:
    """Inject settings/client (used by tests and the demo)."""
    global _settings, _client
    _settings, _client = s, c


def _package(result: QueryResult, *, limit: int) -> dict[str, Any]:
    s = settings()
    rows = result.rows[:limit]
    masked, report = mask_rows(result.columns, rows, s.extra_pii_columns)
    return {
        "columns": result.columns,
        "rows": masked,
        "row_count": len(masked),
        "truncated": len(result.rows) >= limit,
        "masked_columns": sorted(report.masked_columns),
        "masked_values": report.masked_values,
        "note": "Personal data has been masked by the gateway." if report.masked_values else None,
    }


def _visible(table: str) -> bool:
    allowed = settings().allowed_tables
    return not allowed or table.lower() in allowed


# --- tools -------------------------------------------------------------------

@mcp.tool()
async def list_tables() -> list[dict[str, Any]]:
    """List the tables you can query, with their column names."""
    tables = await client().get_schema(settings().data_source_id)
    return [
        {"table": t["name"], "columns": [c["name"] for c in t["columns"]]}
        for t in tables if _visible(t["name"])
    ]


@mcp.tool()
async def describe_table(table: str = Field(description="Table name, e.g. 'consultations'")) -> dict[str, Any]:
    """Show the columns (and types, when Redash reports them) of one table."""
    if not _visible(table):
        return {"error": f"Table '{table}' is not available through this gateway."}
    for t in await client().get_schema(settings().data_source_id):
        if t["name"].lower() == table.lower():
            return {"table": t["name"], "columns": t["columns"]}
    return {"error": f"Table '{table}' not found. Call list_tables to see what exists."}


@mcp.tool()
async def list_saved_queries(
    search: str = Field(default="", description="Optional text to search in query names"),
) -> list[dict[str, Any]]:
    """List curated saved queries (reviewed by the data team). Prefer these over ad-hoc SQL."""
    queries = await client().list_queries(search=search, tag=settings().allowed_query_tag)
    return [
        {
            "id": q["id"],
            "name": q.get("name"),
            "description": q.get("description"),
            "parameters": [p.get("name") for p in (q.get("options") or {}).get("parameters", [])],
        }
        for q in queries
    ]


@mcp.tool()
async def run_saved_query(
    query_id: int = Field(description="Saved query id from list_saved_queries"),
    parameters: dict[str, Any] | None = Field(default=None, description="Query parameters, if the query has any"),
) -> dict[str, Any]:
    """Run a curated saved query and return its (masked) result."""
    s = settings()
    started = time.monotonic()
    try:
        meta = await client().get_query(query_id)
        tag = s.allowed_query_tag
        if tag and tag not in (meta.get("tags") or []):
            raise UnsafeSQLError(f"Query {query_id} is not tagged '{tag}' and is not exposed to the assistant.")
        result = await client().run_saved(query_id, parameters)
        payload = _package(result, limit=s.max_rows)
        write_audit(s.audit_log_path, tool="run_saved_query", query_id=query_id, parameters=parameters,
                    status="ok", rows=payload["row_count"], masked_values=payload["masked_values"],
                    duration_ms=int((time.monotonic() - started) * 1000))
        return payload
    except (UnsafeSQLError, RedashError) as e:
        write_audit(s.audit_log_path, tool="run_saved_query", query_id=query_id, status="rejected", error=str(e))
        return {"error": str(e)}


@mcp.tool()
async def run_sql(
    sql: str = Field(description="A single read-only SELECT statement (PostgreSQL dialect)"),
    purpose: str = Field(description="One sentence: what question this query answers. Recorded in the audit log."),
) -> dict[str, Any]:
    """Run an ad-hoc read-only SQL query. Only SELECT is allowed; a row limit is enforced
    and personal data is masked before the result is returned."""
    s = settings()
    started = time.monotonic()
    try:
        guarded = guard_sql(sql, max_rows=s.max_rows, allowed_tables=s.allowed_tables)
    except UnsafeSQLError as e:
        write_audit(s.audit_log_path, tool="run_sql", purpose=purpose, sql=sql, status="blocked", error=str(e))
        return {"error": f"Query blocked by gateway: {e}"}
    try:
        result = await client().run_adhoc(guarded.sql, s.data_source_id)
    except RedashError as e:
        write_audit(s.audit_log_path, tool="run_sql", purpose=purpose, sql=sql, status="error", error=str(e))
        return {"error": str(e)}
    payload = _package(result, limit=s.max_rows)
    write_audit(s.audit_log_path, tool="run_sql", purpose=purpose, sql=sql, tables=guarded.tables,
                status="ok", rows=payload["row_count"], masked_values=payload["masked_values"],
                duration_ms=int((time.monotonic() - started) * 1000))
    return payload


# --- resources -----------------------------------------------------------------

@mcp.resource("schema://tables", mime_type="application/json")
async def schema_index() -> list[dict[str, Any]]:
    """All visible tables and their columns."""
    return await list_tables()


@mcp.resource("schema://tables/{table}", mime_type="application/json")
async def schema_table(table: str) -> dict[str, Any]:
    """Columns of a single table."""
    return await describe_table(table)


# --- prompts -------------------------------------------------------------------

@mcp.prompt(name="daily_report", description="Daily consultation KPI report for a given date")
def daily_report(date: str = Field(description="YYYY-MM-DD")) -> str:
    return f"""Write a short daily KPI report for {date}.

1. Call list_saved_queries and use a saved KPI query if one exists; otherwise use run_sql.
2. Report: new consultations, contract conversion rate, top 3 inflow channels, top 3 car models.
3. Compare each number with the previous day and with the same weekday last week.
4. Finish with at most three observations a sales manager should act on.
Use a compact markdown table. Do not include any personal data."""


@mcp.prompt(name="funnel_analysis", description="Consultation -> contract funnel between two dates")
def funnel_analysis(
    start_date: str = Field(description="YYYY-MM-DD"),
    end_date: str = Field(description="YYYY-MM-DD"),
) -> str:
    return f"""Analyse the consultation funnel from {start_date} to {end_date}.

Stages: requested -> contacted -> quoted -> contracted (see the consultations.status column).
Break the funnel down by channel and by product type (rent / lease).
Point out the stage with the largest drop-off and propose one hypothesis per segment.
Show the SQL you ran so the analysis can be reproduced."""


@mcp.prompt(name="investigate_metric", description="Find out why a metric changed")
def investigate_metric(
    metric: str = Field(description="e.g. 'contract conversion rate'"),
    period: str = Field(description="e.g. 'last 7 days vs previous 7 days'"),
) -> str:
    return f"""The metric "{metric}" changed over {period}. Find out why.

Start with list_tables. Segment the change by channel, region, product type and car model,
and report which segment explains most of the difference. State your confidence and what
data would be needed to confirm it. Never attempt to identify individual customers."""


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
