"""What every router shares: settings, the live store, the round director, the bot vault,
and the registry of teams of people (`web.team_registry`)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from fastapi.responses import FileResponse, JSONResponse

from web.config import Settings
from web.round_director import RoundDirector
from web.store import Store
from web.submit_store import SubmitVault
from web.team_registry import TeamRegistry

WEB_DIR = Path(__file__).resolve().parent
STATIC = WEB_DIR / "static"
TEMPLATES = WEB_DIR / "templates"


@dataclass(frozen=True)
class AppContext:
    settings: Settings
    store: Store
    director: RoundDirector
    vault: SubmitVault
    registry: TeamRegistry | None = None


def page(name: str, status_code: int = 200) -> FileResponse:
    return FileResponse(TEMPLATES / name, status_code=status_code, media_type="text/html")


def error_json(message: str, http_status: int, **extra: object) -> JSONResponse:
    return JSONResponse({"error": message, **extra}, status_code=http_status)
