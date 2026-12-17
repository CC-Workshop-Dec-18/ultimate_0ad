#!/usr/bin/env python3
"""Submit your team's bot to the Arena. Standard library only.

    TEAM_KEY=<your key> ARENA_URL=https://arena.example python submit.py general.py

Sends a .py as its text and a .zip as a zip, prints the server's verdict, and exits
0 when the bot was accepted, 1 when it was rejected or the upload failed, 2 on bad usage.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

USAGE = "usage: TEAM_KEY=<key> ARENA_URL=<server> python submit.py general.py"


def submit(path: Path, key: str, base: str, timeout: float = 30.0) -> tuple[int, dict, dict]:
    """POST the file to /api/submit. Returns (http status, JSON body, response headers)."""
    data = path.read_bytes()
    ctype = "application/zip" if path.suffix.lower() == ".zip" else "text/x-python; charset=utf-8"
    req = urllib.request.Request(
        base.rstrip("/") + "/api/submit",
        data=data,
        method="POST",
        headers={"X-Team-Key": key, "Content-Type": ctype, "User-Agent": "arena-submit/1"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, _json(resp.read()), dict(resp.headers)
    except urllib.error.HTTPError as err:
        return err.code, _json(err.read()), dict(err.headers or {})


def _json(raw: bytes) -> dict:
    try:
        body = json.loads(raw.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        return {"errors": [raw.decode("utf-8", errors="replace")[:300] or "empty reply"]}
    return body if isinstance(body, dict) else {"errors": [str(body)]}


def verdict_lines(status: int, body: dict, headers: dict) -> list[str]:
    """Human-readable verdict for one reply."""
    if status == 200 and body.get("status") == "accepted":
        return [f"ACCEPTED  id {body.get('id')}", f"  sha256 {body.get('hash')}", f"  files  {', '.join(body.get('files') or [])}"]
    head = {
        403: "REJECTED  wrong or missing team key (TEAM_KEY)",
        413: "REJECTED  file too large",
        423: "LOCKED    a round is live; submit again when the next round opens",
        429: f"WAIT      too many uploads; retry in {headers.get('Retry-After', headers.get('retry-after', '?'))}s",
    }.get(status, f"REJECTED  (HTTP {status})")
    errors = body.get("errors") or ([body["error"]] if body.get("error") else [])
    return [head, *(f"  - {e}" for e in errors)]


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[1] in ("-h", "--help"):
        print(USAGE, file=sys.stderr)
        return 2
    key = os.environ.get("TEAM_KEY", "").strip()
    base = os.environ.get("ARENA_URL", "").strip()
    if not key or not base:
        print("set TEAM_KEY and ARENA_URL\n" + USAGE, file=sys.stderr)
        return 2
    path = Path(argv[1])
    if not path.is_file():
        print(f"no such file: {path}", file=sys.stderr)
        return 2
    try:
        status, body, headers = submit(path, key, base)
    except (urllib.error.URLError, OSError) as err:
        print(f"could not reach {base}: {err}", file=sys.stderr)
        return 1
    print("\n".join(verdict_lines(status, body, headers)))
    return 0 if status == 200 and body.get("status") == "accepted" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
