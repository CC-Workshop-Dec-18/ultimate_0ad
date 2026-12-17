"""GET /api/replays and /api/replays/<match_id>.zip: engine replay folders, zipped for download.

The runner service (`python -m runner.service`) writes `ARENA_REPLAY_INDEX`
(default `<repo>/data/replays/index.json`): `{match_id: {"dir": "...", "ended": bool, "engine": "0.28.0"}}`.
Only ended matches are served. Any valid team, spectator or admin key may download: a replay is the
whole match (no fog), the same as the ended-match history every team can already see.

Open it in stock 0 A.D. 0.28.0: unzip into `<user data>/replays/0.28.0/` and use Replays in the main menu.
"""

from __future__ import annotations

import io
import json
import os
import re
import zipfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Header, Query
from fastapi.responses import JSONResponse, Response

from web.config import Settings
from web.keys import lookup

ROOT = Path(__file__).resolve().parent.parent
_SAFE_ID = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
MAX_REPLAY_BYTES = 64 * 1024 * 1024


def index_path() -> Path:
    env = os.environ.get("ARENA_REPLAY_INDEX", "").strip()
    return Path(env) if env else ROOT / "data" / "replays" / "index.json"


def read_index(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def zip_replay(folder: Path, match_id: str) -> bytes:
    """Zip `folder` as `arena-<match_id>/...` (commands.txt, metadata.json when present)."""
    buf = io.BytesIO()
    total = 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in sorted(folder.iterdir()):
            if not f.is_file() or f.is_symlink():
                continue
            total += f.stat().st_size
            if total > MAX_REPLAY_BYTES:
                raise ValueError("replay too large")
            zf.write(f, f"arena-{match_id}/{f.name}")
    return buf.getvalue()


def replays_router(settings: Settings) -> APIRouter:
    router = APIRouter()

    def key_of(x_team_key: str | None, authorization: str | None, key: str) -> str:
        if x_team_key:
            return x_team_key.strip()
        if authorization and authorization.lower().startswith("bearer "):
            return authorization[7:].strip()
        return key.strip()

    @router.get("/api/replays")
    async def list_replays(
        key: str = Query(""), x_team_key: str | None = Header(None), authorization: str | None = Header(None)
    ):
        if lookup(settings, key_of(x_team_key, authorization, key)) is None:
            return JSONResponse({"error": "unknown key"}, status_code=403)
        idx = read_index(index_path())
        rows = [
            {"match": mid, "engine": row.get("engine", "0.28.0"), "zip": f"/api/replays/{mid}.zip"}
            for mid, row in sorted(idx.items())
            if isinstance(row, dict) and row.get("ended") and _SAFE_ID.match(mid)
        ]
        return {"replays": rows}

    @router.get("/api/replays/{name}")
    async def get_replay(
        name: str,
        key: str = Query(""),
        x_team_key: str | None = Header(None),
        authorization: str | None = Header(None),
    ):
        if lookup(settings, key_of(x_team_key, authorization, key)) is None:
            return JSONResponse({"error": "unknown key"}, status_code=403)
        if not name.endswith(".zip") or not _SAFE_ID.match(name[:-4]):
            return JSONResponse({"error": "use /api/replays/<match_id>.zip"}, status_code=404)
        match_id = name[:-4]
        row = read_index(index_path()).get(match_id)
        if not isinstance(row, dict):
            return JSONResponse({"error": f"no replay for {match_id}"}, status_code=404)
        if not row.get("ended"):
            return JSONResponse({"error": f"{match_id} is still running; replays open after the match"}, status_code=409)
        folder = Path(str(row.get("dir") or ""))
        if not (folder / "commands.txt").is_file():
            return JSONResponse({"error": f"replay files for {match_id} are gone"}, status_code=410)
        try:
            data = zip_replay(folder, match_id)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=413)
        return Response(
            data,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="arena-{match_id}.zip"'},
        )

    return router
