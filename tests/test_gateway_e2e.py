"""End-to-end: the real MCP tools talking to the fake Redash over HTTP."""

import json
import threading

import pytest

from demo import fake_redash
from redash_mcp_gateway import server
from redash_mcp_gateway.config import Settings
from redash_mcp_gateway.redash_client import RedashClient


@pytest.fixture()
def gateway(tmp_path):
    srv = fake_redash.serve(port=0)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    audit = tmp_path / "audit.jsonl"
    s = Settings(redash_url=f"http://127.0.0.1:{port}", api_key=fake_redash.API_KEY,
                 data_source_id=1, max_rows=50, audit_log_path=str(audit))
    server.configure(s, RedashClient(s.redash_url, s.api_key, timeout_s=5))
    yield audit
    srv.shutdown()


async def test_list_tables(gateway):
    tables = {t["table"] for t in await server.list_tables()}
    assert {"customers", "consultations", "dealers"} <= tables


async def test_run_sql_masks_pii_and_audits(gateway):
    res = await server.run_sql(
        sql="SELECT c.name, c.phone, c.email, k.car_model, k.memo FROM customers c "
            "JOIN consultations k ON k.customer_id = c.id WHERE k.memo LIKE '%연락%'",
        purpose="test",
    )
    assert "error" not in res, res
    assert res["row_count"] > 0
    for row in res["rows"]:
        assert "****" in row["phone"]
        assert "***@" in row["email"]
        assert "*" in row["name"]
        assert "-****-" in row["memo"]                # phone number inside the memo text
    log = [json.loads(l) for l in gateway.read_text().splitlines()]
    assert log[-1]["status"] == "ok" and log[-1]["masked_values"] > 0


async def test_row_limit(gateway):
    res = await server.run_sql(sql="SELECT * FROM consultations", purpose="test")
    assert res["row_count"] == 50 and res["truncated"] is True


async def test_write_is_blocked_and_logged(gateway):
    res = await server.run_sql(sql="DELETE FROM customers", purpose="cleanup")
    assert "blocked" in res["error"]
    log = [json.loads(l) for l in gateway.read_text().splitlines()]
    assert log[-1]["status"] == "blocked"


async def test_saved_queries_respect_tag(gateway):
    listed = await server.list_saved_queries(search="")
    ids = {q["id"] for q in listed}
    assert ids == {1, 2}                                # query 3 is not tagged 'mcp'
    res = await server.run_saved_query(query_id=3, parameters=None)
    assert "not exposed" in res["error"]


async def test_run_saved_query_with_parameters(gateway):
    res = await server.run_saved_query(query_id=1, parameters={"date": "2026-10-15"})
    assert "error" not in res, res
    assert res["columns"] == ["channel", "consultations", "contracts"]
