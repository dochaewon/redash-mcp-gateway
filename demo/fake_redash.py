"""A tiny stand-in for Redash, backed by the SQLite demo database.

It implements only the endpoints the gateway uses, so you can try the MCP server
without running a full Redash stack. Queries run on a read-only SQLite connection.

Usage: python demo/fake_redash.py   (listens on http://127.0.0.1:5055, API key "demo-key")
"""

from __future__ import annotations

import json
import sqlite3
import sys
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

DB_PATH = Path(__file__).parent / "demo.db"
API_KEY = "demo-key"

SAVED_QUERIES = {
    1: {
        "id": 1, "name": "Daily consultations by channel", "tags": ["mcp", "kpi"],
        "description": "New consultations and contracts per channel for one day.",
        "query": "SELECT channel, COUNT(*) AS consultations, "
                 "SUM(CASE WHEN status='contracted' THEN 1 ELSE 0 END) AS contracts "
                 "FROM consultations WHERE substr(created_at,1,10) = '{{ date }}' "
                 "GROUP BY channel ORDER BY consultations DESC",
        "options": {"parameters": [{"name": "date", "type": "date"}]},
    },
    2: {
        "id": 2, "name": "Funnel by product type", "tags": ["mcp", "funnel"],
        "description": "Count of consultations per status, split by rent/lease.",
        "query": "SELECT product_type, status, COUNT(*) AS n FROM consultations "
                 "GROUP BY product_type, status ORDER BY product_type, n DESC",
        "options": {"parameters": []},
    },
    3: {
        "id": 3, "name": "[internal] Customer contact export", "tags": ["ops"],
        "description": "Raw customer contacts for the call center. NOT exposed to MCP.",
        "query": "SELECT name, phone, email FROM customers",
        "options": {"parameters": []},
    },
}

_results: dict[int, dict] = {}
_jobs: dict[str, dict] = {}


def run_sql(sql: str) -> dict:
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    started = time.monotonic()
    try:
        cur = con.execute(sql)
        cols = [d[0] for d in cur.description or []]
        rows = [dict(r) for r in cur.fetchall()]
    finally:
        con.close()
    rid = len(_results) + 1
    _results[rid] = {
        "id": rid, "runtime": round(time.monotonic() - started, 4),
        "data": {"columns": [{"name": c} for c in cols], "rows": rows},
    }
    return _results[rid]


def schema() -> list[dict]:
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    try:
        tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        return [
            {"name": t, "columns": [{"name": c[1], "type": c[2].lower()} for c in con.execute(f"PRAGMA table_info({t})")]}
            for t in tables
        ]
    finally:
        con.close()


def as_job(sql: str) -> dict:
    """Mimic Redash's async job flow: return a job, resolved on the next poll."""
    job_id = uuid.uuid4().hex
    try:
        res = run_sql(sql)
        _jobs[job_id] = {"id": job_id, "status": 3, "query_result_id": res["id"], "error": ""}
    except sqlite3.Error as e:
        _jobs[job_id] = {"id": job_id, "status": 4, "query_result_id": None, "error": str(e)}
    return {"job": {"id": job_id, "status": 1}}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # keep stdout clean for MCP stdio users
        sys.stderr.write("fake-redash: " + fmt % args + "\n")

    def _send(self, code: int, body: dict) -> None:
        data = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _authorized(self) -> bool:
        if self.headers.get("Authorization") != f"Key {API_KEY}":
            self._send(401, {"message": "Invalid API key"})
            return False
        return True

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):  # noqa: N802
        if not self._authorized():
            return
        url = urlparse(self.path)
        parts = url.path.strip("/").split("/")
        qs = parse_qs(url.query)
        if url.path == "/api/queries":
            tag = (qs.get("tags") or [""])[0]
            q = (qs.get("q") or [""])[0].lower()
            res = [v for v in SAVED_QUERIES.values() if (not tag or tag in v["tags"]) and q in v["name"].lower()]
            return self._send(200, {"results": res, "count": len(res)})
        if parts[:2] == ["api", "queries"] and len(parts) == 3:
            qid = int(parts[2])
            return self._send(200, SAVED_QUERIES[qid]) if qid in SAVED_QUERIES else self._send(404, {"message": "Not found"})
        if parts[:2] == ["api", "data_sources"] and parts[-1] == "schema":
            return self._send(200, {"schema": schema()})
        if parts[:2] == ["api", "jobs"]:
            job = _jobs.get(parts[2])
            return self._send(200, {"job": job}) if job else self._send(404, {"message": "No such job"})
        if parts[:2] == ["api", "query_results"]:
            res = _results.get(int(parts[2]))
            return self._send(200, {"query_result": res}) if res else self._send(404, {"message": "Not found"})
        self._send(404, {"message": "Not found"})

    def do_POST(self):  # noqa: N802
        if not self._authorized():
            return
        parts = urlparse(self.path).path.strip("/").split("/")
        body = self._body()
        if parts == ["api", "query_results"]:
            return self._send(200, as_job(body["query"]))
        if parts[:2] == ["api", "queries"] and parts[-1] == "results":
            q = SAVED_QUERIES.get(int(parts[2]))
            if not q:
                return self._send(404, {"message": "Not found"})
            sql = q["query"]
            for k, v in (body.get("parameters") or {}).items():
                sql = sql.replace("{{ " + k + " }}", str(v).replace("'", "''"))
            return self._send(200, as_job(sql))
        self._send(404, {"message": "Not found"})


def serve(port: int = 5055) -> ThreadingHTTPServer:
    if not DB_PATH.exists():
        raise SystemExit("demo/demo.db not found - run `python demo/seed.py` first")
    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 5055
    srv = serve(port)
    print(f"Fake Redash on http://127.0.0.1:{port}  (API key: {API_KEY})", file=sys.stderr)
    srv.serve_forever()
