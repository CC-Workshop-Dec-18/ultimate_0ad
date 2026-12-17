"""Read-only data endpoints over `arena_public.db`: SQL, CSV, Parquet, schema.

Any valid team, spectator or admin key may read; the data is ended-match stats only
(see `arena.public_db`), so there is nothing here to filter per team. The key is
taken from `X-Team-Key`, `Authorization: Bearer <key>` or `?key=` and is never logged.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel

from arena import public_export, public_sql
from web.config import KeyRecord, Settings
from web.keys import bearer, lookup
from web.security import request_key

TEMPLATES = Path(__file__).resolve().parent / "templates"


@dataclass(frozen=True)
class DataPolicy:
    """Guards on the read-only SQL endpoint, per key."""

    queries_per_window: int = 30
    window_s: float = 60.0


DEFAULT_DATA_POLICY = DataPolicy()
# Back-compat name used in messages and docs.
QUERIES_PER_MINUTE = DEFAULT_DATA_POLICY.queries_per_window
EXPORT_FORMATS = ("csv", "parquet")


class SqlBody(BaseModel):
    sql: str
    format: str = "json"


def bearer_or_key(authorization: str | None, key: str) -> str:
    """Back-compat helper; routes use `web.security.request_key` (X-Team-Key, Bearer, ?key=)."""
    return bearer(authorization) or key.strip()


@dataclass(frozen=True)
class DataRefusal:
    http_status: int
    error: str


def data_access_refusal(key_record: KeyRecord | None, has_database: bool) -> DataRefusal | None:
    """Any valid key may read ended-match data; nothing to read before the first game ends."""
    if key_record is None:
        return DataRefusal(403, "unknown key")
    if not has_database:
        return DataRefusal(503, "no data yet: no game has finished")
    return None


@dataclass(frozen=True)
class ExportRequest:
    table: str
    file_format: str


def parse_export_name(name: str, is_public_table: Callable[[str], bool]) -> ExportRequest | None:
    """`team_series.parquet` -> ExportRequest, or None for anything not a public table export."""
    table, _, file_format = name.rpartition(".")
    if file_format not in EXPORT_FORMATS or not is_public_table(table):
        return None
    return ExportRequest(table, file_format)


def data_router(settings: Settings, policy: DataPolicy = DEFAULT_DATA_POLICY) -> APIRouter:
    router = APIRouter()
    query_times_by_key: dict[str, tuple[float, ...]] = {}
    running_query_locks: dict[str, threading.Lock] = {}
    registry_lock = threading.Lock()

    def database_path() -> Path | None:
        path = Path(settings.public_db)
        return path if path.is_file() else None

    def error_response(message: str, http_status: int) -> JSONResponse:
        return JSONResponse({"error": message}, status_code=http_status)

    def check_access(key: str) -> tuple[KeyRecord | None, JSONResponse | None]:
        key_record = lookup(settings, key)
        refusal = data_access_refusal(key_record, database_path() is not None)
        if refusal is not None:
            return key_record, error_response(refusal.error, refusal.http_status)
        return key_record, None

    async def execute(key_record: KeyRecord, sql: str, output_format: str) -> Response:
        with registry_lock:
            query_lock = running_query_locks.setdefault(key_record.key, threading.Lock())
            is_allowed, query_times_by_key[key_record.key] = public_sql.allow_query(
                query_times_by_key.get(key_record.key, ()),
                time.monotonic(),
                limit=policy.queries_per_window,
                window_s=policy.window_s,
            )
        if not is_allowed:
            return error_response(f"rate limit: {policy.queries_per_window} queries per minute", 429)
        if not query_lock.acquire(blocking=False):
            return error_response("another query from this key is still running", 429)
        try:
            result = await asyncio.to_thread(public_sql.run_query, database_path(), sql)
        except public_sql.QueryRejected as rejection:
            return error_response(str(rejection), 400)
        finally:
            query_lock.release()
        if output_format == "csv":
            return Response(public_sql.to_csv(result), media_type="text/csv")
        return JSONResponse(public_sql.to_json(result))

    @router.post("/api/data/sql")
    async def sql_post(body: SqlBody, key: str = Depends(request_key)):
        key_record, refusal = check_access(key)
        if refusal:
            return refusal
        return await execute(key_record, body.sql, body.format)

    @router.get("/api/data/query")
    async def sql_get(
        q: str = Query(""),
        format: str = Query("json"),
        key: str = Depends(request_key),
    ):
        key_record, refusal = check_access(key)
        if refusal:
            return refusal
        return await execute(key_record, q, format)

    @router.get("/api/data/schema")
    async def schema(key: str = Depends(request_key)):
        _, refusal = check_access(key)
        if refusal:
            return refusal
        return JSONResponse(await asyncio.to_thread(public_sql.schema, database_path()))

    @router.get("/api/data/revision")
    async def revision(key: str = Depends(request_key)):
        _, refusal = check_access(key)
        if refusal:
            return refusal
        return {"revision": await asyncio.to_thread(public_sql.revision, database_path())}

    @router.get("/api/data/export/{name}")
    async def export(name: str, key: str = Depends(request_key)):
        _, refusal = check_access(key)
        if refusal:
            return refusal
        export_request = parse_export_name(name, public_export.is_public_table)
        if export_request is None:
            return error_response("unknown export; use <table>.csv or <table>.parquet", 404)
        table = export_request.table
        if export_request.file_format == "csv":
            text = await asyncio.to_thread(public_export.table_csv, database_path(), table)
            return Response(text, media_type="text/csv")
        revision_number = await asyncio.to_thread(public_sql.revision, database_path())
        parquet_path = database_path().parent / "export" / f"rev{revision_number}" / f"{table}.parquet"
        try:
            if not parquet_path.is_file():
                await asyncio.to_thread(public_export.table_parquet, database_path(), table, parquet_path)
        except RuntimeError as failure:
            return error_response(str(failure), 501)
        return FileResponse(parquet_path, media_type="application/octet-stream", filename=f"{table}.parquet")

    @router.get("/data/{key}")
    async def data_page(key: str):
        if lookup(settings, key) is None:
            return FileResponse(TEMPLATES / "denied.html", status_code=403, media_type="text/html")
        return FileResponse(TEMPLATES / "data.html", media_type="text/html")

    return router
