"""Read-only data endpoints over `arena_public.db`: SQL, CSV, Parquet, schema.

Any valid team, spectator or admin key may read; the data is ended-match stats only
(see `arena.public_db`), so there is nothing here to filter per team. The key is
taken from `Authorization: Bearer <key>` or `?key=` and is never logged.
"""

from __future__ import annotations

import asyncio
import threading
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Header, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from pydantic import BaseModel

from arena import public_export, public_sql
from web.config import Settings
from web.keys import lookup

TEMPLATES = Path(__file__).resolve().parent / "templates"
QUERIES_PER_MINUTE = 30


class SqlBody(BaseModel):
    sql: str
    format: str = "json"


def bearer_or_key(authorization: str | None, key: str) -> str:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return key.strip()


def data_router(settings: Settings) -> APIRouter:
    router = APIRouter()
    history: dict[str, tuple[float, ...]] = {}
    busy: dict[str, threading.Lock] = {}
    guard = threading.Lock()

    def db_path() -> Path | None:
        path = Path(settings.public_db)
        return path if path.is_file() else None

    def error(message: str, status: int) -> JSONResponse:
        return JSONResponse({"error": message}, status_code=status)

    def gate(key: str) -> tuple[Any, JSONResponse | None]:
        rec = lookup(settings, key)
        if rec is None:
            return None, error("unknown key", 403)
        if db_path() is None:
            return rec, error("no data yet: no game has finished", 503)
        return rec, None

    async def execute(rec: Any, sql: str, fmt: str) -> Response:
        with guard:
            lock = busy.setdefault(rec.key, threading.Lock())
            ok, history[rec.key] = public_sql.allow_query(
                history.get(rec.key, ()), time.monotonic(), limit=QUERIES_PER_MINUTE
            )
        if not ok:
            return error(f"rate limit: {QUERIES_PER_MINUTE} queries per minute", 429)
        if not lock.acquire(blocking=False):
            return error("another query from this key is still running", 429)
        try:
            result = await asyncio.to_thread(public_sql.run_query, db_path(), sql)
        except public_sql.QueryRejected as exc:
            return error(str(exc), 400)
        finally:
            lock.release()
        if fmt == "csv":
            return Response(public_sql.to_csv(result), media_type="text/csv")
        return JSONResponse(public_sql.to_json(result))

    @router.post("/api/data/sql")
    async def sql_post(
        body: SqlBody, authorization: str | None = Header(None), key: str = Query("")
    ):
        rec, err = gate(bearer_or_key(authorization, key))
        if err:
            return err
        return await execute(rec, body.sql, body.format)

    @router.get("/api/data/query")
    async def sql_get(
        q: str = Query(""),
        format: str = Query("json"),
        authorization: str | None = Header(None),
        key: str = Query(""),
    ):
        rec, err = gate(bearer_or_key(authorization, key))
        if err:
            return err
        return await execute(rec, q, format)

    @router.get("/api/data/schema")
    async def schema(authorization: str | None = Header(None), key: str = Query("")):
        _, err = gate(bearer_or_key(authorization, key))
        if err:
            return err
        return JSONResponse(await asyncio.to_thread(public_sql.schema, db_path()))

    @router.get("/api/data/revision")
    async def revision(authorization: str | None = Header(None), key: str = Query("")):
        _, err = gate(bearer_or_key(authorization, key))
        if err:
            return err
        return {"revision": await asyncio.to_thread(public_sql.revision, db_path())}

    @router.get("/api/data/export/{name}")
    async def export(name: str, authorization: str | None = Header(None), key: str = Query("")):
        _, err = gate(bearer_or_key(authorization, key))
        if err:
            return err
        table, _, ext = name.rpartition(".")
        if ext not in ("csv", "parquet") or not public_export.is_public_table(table):
            return error("unknown export; use <table>.csv or <table>.parquet", 404)
        if ext == "csv":
            text = await asyncio.to_thread(public_export.table_csv, db_path(), table)
            return Response(text, media_type="text/csv")
        rev = await asyncio.to_thread(public_sql.revision, db_path())
        out = db_path().parent / "export" / f"rev{rev}" / f"{table}.parquet"
        try:
            if not out.is_file():
                await asyncio.to_thread(public_export.table_parquet, db_path(), table, out)
        except RuntimeError as exc:
            return error(str(exc), 501)
        return FileResponse(out, media_type="application/octet-stream", filename=f"{table}.parquet")

    @router.get("/data/{key}")
    async def data_page(key: str):
        if lookup(settings, key) is None:
            return FileResponse(TEMPLATES / "denied.html", status_code=403, media_type="text/html")
        return FileResponse(TEMPLATES / "data.html", media_type="text/html")

    return router
