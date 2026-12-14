"""Runtime configuration, read from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _csv(value: str | None) -> list[str]:
    if not value:
        return []
    return [v.strip().lower() for v in value.split(",") if v.strip()]


@dataclass(frozen=True)
class Settings:
    redash_url: str
    api_key: str
    data_source_id: int
    max_rows: int = 200
    query_timeout_s: float = 30.0
    audit_log_path: str = "audit.log.jsonl"
    # Extra column names (lower-case) that must always be masked, on top of the built-in rules.
    extra_pii_columns: list[str] = field(default_factory=list)
    # Tables the LLM may read. Empty = every table the data source exposes.
    allowed_tables: list[str] = field(default_factory=list)
    # Only saved queries carrying this Redash tag are exposed to the LLM. Empty = all.
    allowed_query_tag: str = "mcp"

    @classmethod
    def from_env(cls) -> "Settings":
        url = os.environ.get("REDASH_URL", "").rstrip("/")
        key = os.environ.get("REDASH_API_KEY", "")
        if not url or not key:
            raise RuntimeError("REDASH_URL and REDASH_API_KEY must be set")
        return cls(
            redash_url=url,
            api_key=key,
            data_source_id=int(os.environ.get("REDASH_DATA_SOURCE_ID", "1")),
            max_rows=int(os.environ.get("MCP_MAX_ROWS", "200")),
            query_timeout_s=float(os.environ.get("MCP_QUERY_TIMEOUT", "30")),
            audit_log_path=os.environ.get("MCP_AUDIT_LOG", "audit.log.jsonl"),
            extra_pii_columns=_csv(os.environ.get("MCP_PII_COLUMNS")),
            allowed_tables=_csv(os.environ.get("MCP_ALLOWED_TABLES")),
            allowed_query_tag=os.environ.get("MCP_QUERY_TAG", "mcp"),
        )
