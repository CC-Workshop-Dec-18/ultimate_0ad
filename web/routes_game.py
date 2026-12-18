"""Game data for agents: what each civ trains (`GET /api/game/catalog`) and the numbers behind every unit and
building (`GET /api/game/stats`). Both come from files generated from the 0.28.0 templates (`arena/catalog.json`,
`arena/game_stats.json`), fixed for the whole workshop: read once at startup, served as cached bytes with a strong
ETag and a long public max-age (Cloudflare keeps them too). Per request: a dict lookup, never a file read.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Mapping

from fastapi import APIRouter, Query, Request
from fastapi.responses import JSONResponse, Response

from arena.catalog import load_catalog
from arena.game_stats import filter_stats, load_game_stats
from web.app_context import AppContext

GAME_DATA_CACHE = "public, max-age=3600"


@dataclass(frozen=True)
class CachedJson:
    body: bytes
    etag: str


def cached_json(value: Any) -> CachedJson:
    """Pure: compact JSON bytes and their strong ETag."""
    body = json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return CachedJson(body, '"' + hashlib.sha256(body).hexdigest()[:32] + '"')


def civ_code(raw: str, civs: tuple[str, ...], team_civs: Mapping[str, str]) -> str | None:
    """Pure: a civ code (`rome`, `athen`, `cart`) or a team slug (`athens`, `carthage`) → the civ code; '' for all; None if unknown."""
    value = raw.strip().lower()
    if not value:
        return ""
    if value in civs:
        return value
    return team_civs.get(value)


def answer(request: Request, cached: CachedJson) -> Response:
    headers = {"Cache-Control": GAME_DATA_CACHE, "ETag": cached.etag}
    if request.headers.get("if-none-match") == cached.etag:
        return Response(status_code=304, headers=headers)
    return Response(cached.body, media_type="application/json", headers=headers)


def game_router(context: AppContext) -> APIRouter:
    router = APIRouter()
    catalog = load_catalog()
    stats = load_game_stats()
    catalog_bytes = cached_json(catalog)
    civs = tuple(catalog.get("civs") or ())
    kinds = tuple(sorted({*stats.get("units", {}), *stats.get("structures", {})}))
    nations = getattr(context.registry, "nations_by_slug", {}) or {}
    team_civs = {slug: nation.civ for slug, nation in nations.items()}

    @lru_cache(maxsize=512)  # bounded: at most (civs + teams + 1) × (kinds + 1) answers, all valid
    def stats_bytes(civ: str, kind: str) -> CachedJson:
        return cached_json(filter_stats(stats, civ, kind))

    @router.get("/api/game/catalog")
    async def api_game_catalog(request: Request):
        return answer(request, catalog_bytes)

    @router.get("/api/game/stats")
    async def api_game_stats(request: Request, civ: str = Query("", max_length=40), kind: str = Query("", max_length=40)):
        code = civ_code(civ, civs, team_civs)
        if code is None:
            return JSONResponse({"ok": False, "error": f"unknown civ {civ!r}: use a civ code ({', '.join(civs)}) or a team slug ({', '.join(team_civs)})"},
                                status_code=400)
        wanted = kind.strip().lower()
        if wanted and wanted not in kinds:
            return JSONResponse({"ok": False, "error": f"unknown kind {kind!r}: one of {', '.join(kinds)}"}, status_code=400)
        return answer(request, stats_bytes(code, wanted))

    return router
