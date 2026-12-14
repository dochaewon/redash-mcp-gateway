"""Append-only JSONL audit log: who asked for what, and what came back."""

from __future__ import annotations

import hashlib
import json
import os
import threading
from datetime import datetime, timezone
from typing import Any

_lock = threading.Lock()


def write_audit(path: str, **event: Any) -> None:
    record = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "actor": os.environ.get("MCP_ACTOR", os.environ.get("USER", "unknown")),
        **event,
    }
    if "sql" in record and record["sql"]:
        record["sql_sha256"] = hashlib.sha256(record["sql"].encode()).hexdigest()[:16]
    line = json.dumps(record, ensure_ascii=False, default=str)
    with _lock:
        with open(path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
