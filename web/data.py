"""Read-only data endpoints over `arena_public.db`: SQL, CSV, Parquet, schema, and the whole file.

Anyone may read; the data is ended-match stats (see `arena.public_db`) plus the revealed rounds' prompts
and bots (`web/public_reveals.py`: only rounds whose match has ended), so there is nothing here to filter
per team. Every endpoint reads the same snapshot, built once per public revision.
`GET /api/data/export/arena_public.db` is that snapshot as one SQLite file, for sqlite3 or DuckDB.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable, Mapping
from html import escape
from typing import Any
from dataclasses import dataclass
from pathlib import Path

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from pydantic import BaseModel

from arena import public_export, public_sql
from web.config import KeyRecord, Settings
from web.keys import bearer, viewer_of
from web.public_reveals import SNAPSHOT_NAME, Snapshot, SnapshotBuilder
from web.routes_bot import STARTER_BOT
from web.security import client_ip, request_key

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
# Exports (the whole database, or one table as CSV/Parquet) are files built once per revision beside the
# snapshot. All of it is revealed data, so Cloudflare may keep it: a minute fresh, then served stale while it
# checks (the ETag names the revision, so an unchanged file answers 304) for up to ten minutes.
EXPORT_CACHE_CONTROL = "public, max-age=60, stale-while-revalidate=600"
EXPORT_MEDIA_TYPES = {"csv": "text/csv; charset=utf-8", "parquet": "application/vnd.apache.parquet"}
SNAPSHOT_MEDIA_TYPE = "application/vnd.sqlite3"


class SqlBody(BaseModel):
    sql: str
    format: str = "json"

MAX_QUOTAS = 10_000  # above this many callers, forget them all (bounds memory)


def bearer_or_key(authorization: str | None, key: str) -> str:
    """Back-compat helper; routes use `web.security.request_key` (X-Team-Key, Bearer, ?key=)."""
    return bearer(authorization) or key.strip()


@dataclass(frozen=True)
class DataRefusal:
    http_status: int
    error: str


def data_access_refusal(key_record: KeyRecord | None, has_database: bool) -> DataRefusal | None:
    """Anyone may read ended-match data (no team secrets); nothing to read before the first game ends."""
    if key_record is None:
        return DataRefusal(403, "unknown key")
    if not has_database:
        return DataRefusal(503, "no data yet: no game has finished")
    return None


def query_quota_id(viewer: KeyRecord, client_address: str) -> str:
    """Whose SQL budget a query spends: a team's (`?team=` or its old key), the admin's, else the caller's IP. Pure."""
    if viewer.role == "team":
        return f"team:{viewer.slug}"
    if viewer.role == "admin":
        return "admin"
    return f"ip:{client_address}"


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


def export_etag(snapshot: Snapshot, file_name: str) -> str:
    """One ETag per file per revision. Pure."""
    return snapshot.etag[:-1] + "-" + file_name + '"'


def export_response(path: Path, snapshot: Snapshot, media_type: str, if_none_match: str) -> Response:
    """A file built for this revision (the database, or a table as CSV/Parquet): ETag, short public cache,
    304 when the caller already has it; ranges and HEAD for DuckDB come from FileResponse."""
    etag = export_etag(snapshot, path.name)
    headers = {"etag": etag, "cache-control": EXPORT_CACHE_CONTROL, "x-arena-revision": str(snapshot.revision)}
    if etag in [tag.strip().removeprefix("W/") for tag in if_none_match.split(",")]:
        return Response(status_code=304, headers=headers)
    return FileResponse(path, media_type=media_type, filename=path.name, headers=headers)


def export_tables(snapshot_path: Path) -> list[str]:
    """The public tables in this file (the revealed prompts and bots included when the snapshot has them)."""
    return [table["name"] for table in public_sql.schema(snapshot_path)["tables"]]


def export_listing(revision: int, sizes: Mapping[str, int | None]) -> dict[str, Any]:
    """The /data/ index: each file's name, short URL and size, database first. Pure."""
    names = sorted(sizes, key=lambda name: (name != SNAPSHOT_NAME, name))
    return {"revision": revision, "cache": EXPORT_CACHE_CONTROL,
            "files": [{"name": name, "url": f"/data/{name}", "bytes": sizes[name]} for name in names]}


def size_text(size_bytes: int | None) -> str:
    """`2.1 MB`, `14 KB`, or `not available`. Pure."""
    if size_bytes is None:
        return "not available"
    if size_bytes >= 1_000_000:
        return f"{size_bytes / 1_000_000:.1f} MB"
    return f"{max(1, round(size_bytes / 1000))} KB"


def index_html(listing_json: Mapping[str, Any]) -> str:
    """A plain page listing the files (names are table names: no user text). Pure."""
    rows = "".join(f'<tr><td><a href="{escape(row["url"])}">{escape(row["name"])}</a></td><td>{size_text(row["bytes"])}</td></tr>'
                   for row in listing_json["files"])
    revision = listing_json["revision"]
    heading = f"revision {revision}" if revision is not None else "no data yet: no game has finished"
    return ("<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width, initial-scale=1'>"
            "<title>Arena data files</title><link rel='stylesheet' href='/static/css/arena.css?v=au3'></head>"
            "<body><main style='max-width:46rem;margin:2rem auto;padding:0 1rem'>"
            f"<h1>Arena data files</h1><p>Finished, revealed rounds only; {escape(heading)}. "
            "Query them with DuckDB straight from the URL, or download the whole database. "
            "JSON: <a href='/data/index.json'>/data/index.json</a>. Guide: <a href='/docs'>/docs</a>.</p>"
            f"<table><thead><tr><th>File</th><th>Size</th></tr></thead><tbody>{rows}</tbody></table></main></body></html>")


def data_router(settings: Settings, policy: DataPolicy = DEFAULT_DATA_POLICY) -> APIRouter:
    router = APIRouter()
    snapshots = SnapshotBuilder(Path(settings.public_db), Path(settings.league_dir), STARTER_BOT)
    export_lock = threading.Lock()
    query_times_by_key: dict[str, tuple[float, ...]] = {}
    running_query_locks: dict[str, threading.Lock] = {}
    registry_lock = threading.Lock()

    def database_path() -> Path | None:
        path = Path(settings.public_db)
        return path if path.is_file() else None

    async def current_snapshot() -> Snapshot | None:
        """The served snapshot (public file + revealed prompts and bots), built off the event loop."""
        path = database_path()
        if path is None:
            return None
        revision_number = await asyncio.to_thread(public_sql.revision, path)
        return await asyncio.to_thread(snapshots.get, revision_number)

    async def queryable_path() -> Path | None:
        """What queries read: the snapshot; the runner's own file if the snapshot cannot be built (fail soft)."""
        snapshot = await current_snapshot()
        return snapshot.path if snapshot is not None else database_path()

    def error_response(message: str, http_status: int) -> JSONResponse:
        return JSONResponse({"error": message}, status_code=http_status)

    def check_access(key: str, team: str = "") -> tuple[KeyRecord | None, JSONResponse | None]:
        key_record = viewer_of(settings, key, team)
        refusal = data_access_refusal(key_record, database_path() is not None)
        if refusal is not None:
            return key_record, error_response(refusal.error, refusal.http_status)
        return key_record, None

    async def execute(quota_id: str, sql: str, output_format: str) -> Response:
        with registry_lock:
            if len(query_times_by_key) > MAX_QUOTAS:
                query_times_by_key.clear()
            query_lock = running_query_locks.setdefault(quota_id, threading.Lock())
            is_allowed, query_times_by_key[quota_id] = public_sql.allow_query(
                query_times_by_key.get(quota_id, ()),
                time.monotonic(),
                limit=policy.queries_per_window,
                window_s=policy.window_s,
            )
        if not is_allowed:
            return error_response(f"rate limit: {policy.queries_per_window} queries per minute", 429)
        if not query_lock.acquire(blocking=False):
            return error_response("another query from you is still running", 429)
        try:
            result = await asyncio.to_thread(public_sql.run_query, await queryable_path(), sql)
        except public_sql.QueryRejected as rejection:
            return error_response(str(rejection), 400)
        finally:
            query_lock.release()
        if output_format == "csv":
            return Response(public_sql.to_csv(result), media_type="text/csv")
        return JSONResponse(public_sql.to_json(result))

    @router.post("/api/data/sql")
    async def sql_post(request: Request, body: SqlBody, key: str = Depends(request_key), team: str = Query("")):
        key_record, refusal = check_access(key, team)
        if refusal:
            return refusal
        return await execute(query_quota_id(key_record, client_ip(request.scope)), body.sql, body.format)

    @router.get("/api/data/query")
    async def sql_get(
        request: Request,
        q: str = Query(""),
        format: str = Query("json"),
        key: str = Depends(request_key),
        team: str = Query(""),
    ):
        key_record, refusal = check_access(key, team)
        if refusal:
            return refusal
        return await execute(query_quota_id(key_record, client_ip(request.scope)), q, format)

    @router.get("/api/data/schema")
    async def schema(key: str = Depends(request_key)):
        _, refusal = check_access(key)
        if refusal:
            return refusal
        return JSONResponse(await asyncio.to_thread(public_sql.schema, await queryable_path()))

    @router.get("/api/data/revision")
    async def revision(key: str = Depends(request_key)):
        _, refusal = check_access(key)
        if refusal:
            return refusal
        return {"revision": await asyncio.to_thread(public_sql.revision, database_path())}

    def build_export(snapshot: Snapshot, export_request: ExportRequest) -> Path:
        """I/O, in a thread: `<table>.csv|.parquet` beside the snapshot, built once per revision (one at a time)."""
        target = snapshot.path.parent / f"{export_request.table}.{export_request.file_format}"
        with export_lock:
            if not target.is_file():
                if export_request.file_format == "csv":
                    temporary = target.with_name(target.name + ".tmp")
                    temporary.write_text(public_export.table_csv(snapshot.path, export_request.table), "utf-8")
                    temporary.replace(target)
                else:
                    public_export.table_parquet(snapshot.path, export_request.table, target)
        return target

    async def serve_export(request: Request, name: str) -> Response:
        """One export file for the current revision: the database, or a table as CSV/Parquet."""
        if database_path() is None:
            return error_response("no data yet: no game has finished", 503)
        export_request = None if name == SNAPSHOT_NAME else parse_export_name(name, public_export.is_public_table)
        if name != SNAPSHOT_NAME and export_request is None:
            return error_response(f"unknown export; use {SNAPSHOT_NAME}, <table>.csv or <table>.parquet (list: /data/)", 404)
        snapshot = await current_snapshot()
        if snapshot is None:
            return error_response("the database could not be copied just now; try again in a minute", 503)
        if export_request is None:
            return export_response(snapshot.path, snapshot, SNAPSHOT_MEDIA_TYPE, request.headers.get("if-none-match", ""))
        try:
            path = await asyncio.to_thread(build_export, snapshot, export_request)
        except RuntimeError as failure:
            return error_response(str(failure), 501)
        return export_response(path, snapshot, EXPORT_MEDIA_TYPES[export_request.file_format], request.headers.get("if-none-match", ""))

    def build_every_export(snapshot: Snapshot) -> dict[str, int | None]:
        """I/O, in a thread: every table as CSV and Parquet (once per revision); file name -> bytes (None: not built)."""
        sizes: dict[str, int | None] = {SNAPSHOT_NAME: snapshot.path.stat().st_size}
        for table in export_tables(snapshot.path):
            for file_format in EXPORT_FORMATS:
                try:
                    sizes[f"{table}.{file_format}"] = build_export(snapshot, ExportRequest(table, file_format)).stat().st_size
                except (RuntimeError, OSError, KeyError):
                    sizes[f"{table}.{file_format}"] = None
        return sizes

    async def listing() -> dict[str, Any] | None:
        snapshot = await current_snapshot()
        if snapshot is None:
            return None
        return export_listing(snapshot.revision, await asyncio.to_thread(build_every_export, snapshot))

    # GET and HEAD: DuckDB (httpfs) asks HEAD for the size, then reads ranges, straight from the URL.
    @router.get("/api/data/export/{name}")
    @router.head("/api/data/export/{name}", include_in_schema=False)
    async def export(request: Request, name: str):
        return await serve_export(request, name)

    @router.get("/data/index.json")
    async def data_index_json():
        """Every downloadable file of the current revision, with its size and URL."""
        files = await listing()
        if files is None:
            return error_response("no data yet: no game has finished", 503)
        return JSONResponse(files, headers={"cache-control": EXPORT_CACHE_CONTROL})

    @router.get("/data/")
    async def data_index():
        files = await listing()
        if files is None:
            return HTMLResponse(index_html({"revision": None, "files": []}), status_code=503)
        return HTMLResponse(index_html(files))

    # /data/<table>.parquet, /data/<table>.csv, /data/arena_public.db: the same files as /api/data/export/<name>.
    # Anything else under /data/ is the old keyed data page.
    @router.get("/data/{name}")
    @router.head("/data/{name}", include_in_schema=False)
    async def data_page(request: Request, name: str):
        if name == SNAPSHOT_NAME or name.endswith(tuple("." + file_format for file_format in EXPORT_FORMATS)):
            return await serve_export(request, name)
        return FileResponse(TEMPLATES / "data.html", media_type="text/html")

    return router
