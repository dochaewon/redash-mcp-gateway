"""Read-only SQL guard.

Every ad-hoc query from the LLM passes through `guard_sql` before it reaches Redash.
The guard parses the SQL (it does not pattern-match keywords), so tricks such as
comments, string literals or mixed case do not get past it.

Rules:
  1. Exactly one statement.
  2. The statement must be a SELECT (optionally with CTEs / UNION).
  3. No data-modifying or DDL node anywhere in the tree (e.g. a CTE with DELETE).
  4. No SELECT ... INTO (creates a table in Postgres).
  5. No dangerous functions (pg_sleep, pg_read_file, dblink, ...).
  6. Optional table allow-list.
  7. A row limit is always enforced by wrapping the query.
"""

from __future__ import annotations

from dataclasses import dataclass

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

FORBIDDEN_NODES: tuple[type[exp.Expression], ...] = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Merge,
    exp.Create,
    exp.Drop,
    exp.Alter,
    exp.TruncateTable,
    exp.Command,  # GRANT, COPY, VACUUM, CALL ... parse as generic commands
    exp.Into,
)

FORBIDDEN_FUNCTIONS = {
    "pg_sleep",
    "pg_read_file",
    "pg_read_binary_file",
    "pg_ls_dir",
    "pg_terminate_backend",
    "pg_cancel_backend",
    "dblink",
    "lo_import",
    "lo_export",
    "set_config",
}


class UnsafeSQLError(ValueError):
    """Raised when a query is rejected by the guard."""


@dataclass(frozen=True)
class GuardedQuery:
    sql: str            # the SQL actually sent to Redash (limit enforced)
    tables: list[str]   # tables referenced by the query


def _function_names(tree: exp.Expression) -> set[str]:
    names = set()
    for fn in tree.find_all(exp.Func):
        if isinstance(fn, exp.Anonymous):
            names.add(str(fn.this).lower())
        else:
            names.add(fn.sql_name().lower())
    return names


def guard_sql(
    sql: str,
    *,
    max_rows: int,
    allowed_tables: list[str] | None = None,
    dialect: str = "postgres",
) -> GuardedQuery:
    if not sql or not sql.strip():
        raise UnsafeSQLError("Empty query.")

    try:
        statements = [s for s in sqlglot.parse(sql, read=dialect) if s is not None]
    except ParseError as e:
        raise UnsafeSQLError(f"Could not parse SQL: {e.errors[0]['description'] if e.errors else e}") from e

    if len(statements) != 1:
        raise UnsafeSQLError("Only a single statement is allowed.")
    tree = statements[0]

    if not isinstance(tree, (exp.Select, exp.Union, exp.Except, exp.Intersect)):
        raise UnsafeSQLError(f"Only SELECT queries are allowed (got {tree.key.upper()}).")

    for node_type in FORBIDDEN_NODES:
        if tree.find(node_type) is not None:
            raise UnsafeSQLError(f"Forbidden operation in query: {node_type.__name__.upper()}.")

    bad_fns = _function_names(tree) & FORBIDDEN_FUNCTIONS
    if bad_fns:
        raise UnsafeSQLError(f"Forbidden function(s): {', '.join(sorted(bad_fns))}.")

    cte_names = {cte.alias_or_name.lower() for cte in tree.find_all(exp.CTE)}
    tables = sorted(
        {t.name.lower() for t in tree.find_all(exp.Table) if t.name and t.name.lower() not in cte_names}
    )

    if allowed_tables:
        allowed = {t.lower() for t in allowed_tables}
        blocked = [t for t in tables if t not in allowed]
        if blocked:
            raise UnsafeSQLError(f"Table(s) not allowed: {', '.join(blocked)}.")

    inner = tree.sql(dialect=dialect)
    limited = f"SELECT * FROM ({inner}) AS _mcp_q LIMIT {int(max_rows)}"
    return GuardedQuery(sql=limited, tables=tables)
