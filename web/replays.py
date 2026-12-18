"""GET /api/replays and /api/replays/<match_id>.zip: engine replay folders, zipped for download.

The runner service (`python -m runner.service`) writes `ARENA_REPLAY_INDEX`
(default `<repo>/data/replays/index.json`): `{match_id: {"dir": "...", "ended": bool, "engine": "0.28.0"}}`.
Only ended matches are served, to anyone (no team secrets): a replay is the whole match (no fog), the
same as the ended-match history. Downloads are rate limited per address (`replay` in web/security.py).

Open it in stock 0 A.D. 0.28.0: unzip into `<user data>/replays/0.28.0/` and use Replays in the main menu.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import re
import threading
import zipfile
from collections import OrderedDict
from pathlib import Path
from typing import Any

from fastapi import APIRouter
from fastapi.responses import JSONResponse, Response

from web.config import Settings

ROOT = Path(__file__).resolve().parent.parent
_SAFE_ID = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
MAX_REPLAY_BYTES = 64 * 1024 * 1024
# Built zips kept in memory (an ended match's replay never changes): a burst after a reveal zips it once.
ZIP_CACHE_BYTES = 128 * 1024 * 1024
# Cloudflare caches .zip by default: ten minutes is enough for a review's burst and never outlives a
# reset (a new tournament may reuse match ids like R1-M1).
REPLAY_CACHE_CONTROL = "public, max-age=600"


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


def folder_stamp(folder: Path) -> tuple:
    """What identifies a replay folder's contents: each file's name, size and change time."""
    return tuple((f.name, f.stat().st_size, f.stat().st_mtime_ns) for f in sorted(folder.iterdir()) if f.is_file() and not f.is_symlink())


class ZipCache:
    """Edge: built replay zips by (folder, stamp), bounded in bytes, oldest out first."""

    def __init__(self, max_bytes: int = ZIP_CACHE_BYTES) -> None:
        self.max_bytes = max_bytes
        self.entries: OrderedDict[tuple, tuple[bytes, str]] = OrderedDict()
        self.total_bytes = 0
        self.lock = threading.Lock()

    def get(self, folder: Path, match_id: str) -> tuple[bytes, str]:
        """The zip and its ETag (made in the caller's thread, never on the event loop)."""
        key = (str(folder), match_id, folder_stamp(folder))
        with self.lock:
            if key in self.entries:
                self.entries.move_to_end(key)
                return self.entries[key]
            data = zip_replay(folder, match_id)
            entry = (data, '"' + hashlib.blake2b(data, digest_size=12).hexdigest() + '"')
            if len(data) <= self.max_bytes:
                self.entries[key] = entry
                self.total_bytes += len(data)
            while self.total_bytes > self.max_bytes and self.entries:
                _, (dropped, _) = self.entries.popitem(last=False)
                self.total_bytes -= len(dropped)
        return entry


def replays_router(settings: Settings) -> APIRouter:
    router = APIRouter()
    zips = ZipCache()

    @router.get("/api/replays")
    async def list_replays():
        idx = read_index(index_path())
        rows = [
            {"match": mid, "engine": row.get("engine", "0.28.0"), "zip": f"/api/replays/{mid}.zip"}
            for mid, row in sorted(idx.items())
            if isinstance(row, dict) and row.get("ended") and _SAFE_ID.match(mid)
        ]
        return {"replays": rows}

    @router.get("/api/replays/{name}")
    async def get_replay(name: str):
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
            data, etag = await asyncio.to_thread(zips.get, folder, match_id)  # zipping must not hold the event loop
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=413)
        except OSError:
            return JSONResponse({"error": f"replay files for {match_id} are gone"}, status_code=410)
        return Response(
            data,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="arena-{match_id}.zip"',
                     "Cache-Control": REPLAY_CACHE_CONTROL,
                     "ETag": etag},
        )

    return router
