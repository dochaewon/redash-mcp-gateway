"""Minimal async client for the parts of the Redash REST API the gateway needs."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any

import httpx

JOB_DONE, JOB_FAILED, JOB_CANCELLED = 3, 4, 5


class RedashError(RuntimeError):
    pass


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[dict[str, Any]]
    runtime_s: float | None = None


class RedashClient:
    def __init__(self, base_url: str, api_key: str, timeout_s: float = 30.0,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._timeout_s = timeout_s
        self._http = httpx.AsyncClient(
            base_url=base_url,
            headers={"Authorization": f"Key {api_key}"},
            timeout=httpx.Timeout(15.0),
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._http.aclose()

    async def _get(self, path: str, **params: Any) -> dict[str, Any]:
        r = await self._http.get(path, params=params or None)
        self._raise_for(r)
        return r.json()

    async def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        r = await self._http.post(path, json=body)
        self._raise_for(r)
        return r.json()

    @staticmethod
    def _raise_for(r: httpx.Response) -> None:
        if r.status_code >= 400:
            try:
                msg = r.json().get("message", r.text)
            except ValueError:
                msg = r.text
            raise RedashError(f"Redash API {r.request.method} {r.request.url.path} -> {r.status_code}: {msg}")

    # --- catalogue -----------------------------------------------------------

    async def list_queries(self, search: str = "", tag: str = "") -> list[dict[str, Any]]:
        params: dict[str, Any] = {"page_size": 100}
        if search:
            params["q"] = search
        if tag:
            params["tags"] = tag
        data = await self._get("/api/queries", **params)
        return data.get("results", [])

    async def get_query(self, query_id: int) -> dict[str, Any]:
        return await self._get(f"/api/queries/{query_id}")

    async def get_schema(self, data_source_id: int) -> list[dict[str, Any]]:
        data = await self._get(f"/api/data_sources/{data_source_id}/schema")
        tables = data.get("schema", [])
        # Redash returns columns either as plain strings or as {"name","type"} dicts.
        for t in tables:
            t["columns"] = [c if isinstance(c, dict) else {"name": c} for c in t.get("columns", [])]
        return tables

    # --- execution -----------------------------------------------------------

    async def run_adhoc(self, sql: str, data_source_id: int) -> QueryResult:
        data = await self._post("/api/query_results",
                                {"data_source_id": data_source_id, "query": sql, "max_age": 0})
        return await self._resolve(data)

    async def run_saved(self, query_id: int, parameters: dict[str, Any] | None = None) -> QueryResult:
        data = await self._post(f"/api/queries/{query_id}/results",
                                {"parameters": parameters or {}, "max_age": 0})
        return await self._resolve(data)

    async def _resolve(self, data: dict[str, Any]) -> QueryResult:
        if "query_result" in data:
            return self._to_result(data["query_result"])
        job = data.get("job") or {}
        result_id = await self._wait_for_job(job["id"])
        res = await self._get(f"/api/query_results/{result_id}")
        return self._to_result(res["query_result"])

    async def _wait_for_job(self, job_id: str) -> int:
        deadline = time.monotonic() + self._timeout_s
        delay = 0.2
        while time.monotonic() < deadline:
            job = (await self._get(f"/api/jobs/{job_id}"))["job"]
            status = job.get("status")
            if status == JOB_DONE:
                return job["query_result_id"]
            if status in (JOB_FAILED, JOB_CANCELLED):
                raise RedashError(f"Query failed: {job.get('error') or 'cancelled'}")
            await asyncio.sleep(delay)
            delay = min(delay * 1.5, 2.0)
        raise RedashError(f"Query timed out after {self._timeout_s:.0f}s")

    @staticmethod
    def _to_result(qr: dict[str, Any]) -> QueryResult:
        data = qr.get("data", {})
        columns = [c["name"] if isinstance(c, dict) else c for c in data.get("columns", [])]
        return QueryResult(columns=columns, rows=data.get("rows", []), runtime_s=qr.get("runtime"))
