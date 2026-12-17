"""Manual fallback for match control. One command each; talks to the live admin on 127.0.0.1:8200.

    python3 ctl.py start [ROUND]       start round ROUND (default: next) with the bots in league/active
    python3 ctl.py next                next match in this round
    python3 ctl.py end                 end the running match
    python3 ctl.py speed 2             sim speed (0.5 to 16), or: speed up / speed down
    python3 ctl.py status | pause | resume | restart | auto-next SECONDS

Exit code 0 on success, 1 on a refused or failed action, 2 when nothing answers.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ADMIN = os.environ.get("ARENA_LIVE_ADMIN", "http://127.0.0.1:8200")
LEAGUE = Path(os.environ.get("ARENA_LEAGUE_DIR", "league"))


def pins_from_league(league: Path, teams: list[str]) -> dict[str, dict[str, str]]:
    """Pin each team's league/active/<team> symlink target. A team without one gets the starter."""
    pins: dict[str, dict[str, str]] = {}
    for team in teams:
        link = league / "active" / team
        if link.exists():
            target = link.resolve()
            pins[team] = {"sha": target.parent.name.rsplit("-", 1)[-1], "path": str(target), "source": "bot"}
        else:
            pins[team] = {"sha": "", "path": "", "source": "starter"}
    return pins


def build_request(argv: list[str], league: Path = LEAGUE, teams: list[str] | None = None) -> tuple[str, str, dict[str, Any]]:
    """(method, path, body) for the CLI arguments. Raises ValueError on bad usage."""
    if not argv:
        raise ValueError("usage: ctl.py start|next|end|speed|status|pause|resume|restart|auto-next")
    command, rest = argv[0], argv[1:]
    if command == "status":
        return "GET", "/status", {}
    if command == "start":
        body: dict[str, Any] = {"pins": pins_from_league(league, teams or ["sparta", "gaul"])}
        if rest:
            body["round"] = int(rest[0])
        return "POST", "/start", body
    if command in ("next", "end", "pause", "resume", "restart"):
        return "POST", f"/{command}", {}
    if command == "speed":
        if not rest:
            raise ValueError("speed needs a number, up or down")
        if rest[0] in ("up", "down"):
            return "POST", "/speed", {"step": rest[0]}
        return "POST", "/speed", {"speed": float(rest[0])}
    if command == "auto-next":
        if not rest:
            raise ValueError("auto-next needs seconds")
        return "POST", "/config", {"auto_next_s": float(rest[0])}
    raise ValueError(f"unknown command {command}")


def call(method: str, path: str, body: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    data = json.dumps(body).encode() if method == "POST" else None
    request = urllib.request.Request(ADMIN + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read() or b"{}")


def main(argv: list[str]) -> int:
    try:
        method, path, body = build_request(argv)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 1
    try:
        code, payload = call(method, path, body)
    except (urllib.error.URLError, OSError) as exc:
        print(f"nothing answers at {ADMIN}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(payload, indent=2))
    return 0 if code == 200 and payload.get("ok", True) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
