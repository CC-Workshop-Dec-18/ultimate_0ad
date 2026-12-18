#!/usr/bin/env python3
"""Organiser tool: upload a bot file for a team to the Arena. Standard library only.

    TEAM=rome NAME=Ada ARENA_ADMIN_KEY=<admin key> ARENA_URL=https://arena.example python submit.py strategy.py
    python submit.py --team rome --name Ada strategy.py      # ARENA_ADMIN_KEY and ARENA_URL from the environment

Participants send their team's prompt from the team page instead: a direct file upload needs
the admin key (sent as `Authorization: Bearer`). There are no team keys. Sends multipart fields
`team`, `name` and `bot` (a .py as text, a .zip as a zip), prints the server's verdict and its
`note`, and exits 0 when the bot was accepted, 1 when it was rejected or the upload failed,
2 on bad usage.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

USAGE = "usage: TEAM=<slug> NAME=<who> ARENA_ADMIN_KEY=<admin key> ARENA_URL=<server> python submit.py strategy.py"


@dataclass(frozen=True)
class Upload:
    path: Path
    team: str
    name: str
    admin_key: str
    arena_url: str


@dataclass(frozen=True)
class MultipartBody:
    content_type: str
    data: bytes


def multipart_body(fields: dict[str, str], file_field: str, file_name: str, file_bytes: bytes, file_type: str) -> MultipartBody:
    """Encode text fields plus one file as multipart/form-data."""
    boundary = "arena-" + secrets.token_hex(12)
    parts: list[bytes] = []
    for field_name, value in fields.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{field_name}"\r\n\r\n{value}\r\n'.encode("utf-8")
        )
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; filename="{file_name}"\r\n'
        f"Content-Type: {file_type}\r\n\r\n".encode("utf-8")
        + file_bytes
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    return MultipartBody(content_type=f"multipart/form-data; boundary={boundary}", data=b"".join(parts))


def submit(upload: Upload, timeout_s: float = 30.0) -> tuple[int, dict, dict]:
    """POST the file to /api/submit. Returns (http status, JSON body, response headers)."""
    is_zip = upload.path.suffix.lower() == ".zip"
    body = multipart_body(
        {"team": upload.team, "name": upload.name},
        "bot",
        upload.path.name,
        upload.path.read_bytes(),
        "application/zip" if is_zip else "text/x-python; charset=utf-8",
    )
    request = urllib.request.Request(
        upload.arena_url.rstrip("/") + "/api/submit",
        data=body.data,
        method="POST",
        headers={
            "Authorization": f"Bearer {upload.admin_key}",
            "Content-Type": body.content_type,
            "User-Agent": "arena-submit/2",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            return response.status, parse_json(response.read()), dict(response.headers)
    except urllib.error.HTTPError as error:
        return error.code, parse_json(error.read()), dict(error.headers or {})


def parse_json(raw: bytes) -> dict:
    try:
        body = json.loads(raw.decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        return {"errors": [raw.decode("utf-8", errors="replace")[:300] or "empty reply"]}
    return body if isinstance(body, dict) else {"errors": [str(body)]}


def verdict_lines(status: int, body: dict, headers: dict) -> list[str]:
    """Human-readable verdict for one reply."""
    if status == 200 and body.get("status") == "accepted":
        lines = [f"ACCEPTED  id {body.get('id')}", f"  sha256 {body.get('hash')}", f"  files  {', '.join(body.get('files') or [])}"]
        return lines + ([body["note"]] if body.get("note") else [])
    headline = {
        400: "REJECTED  missing or unknown team or name (TEAM=<slug>, NAME=<who>)",
        403: "REJECTED  file uploads need the admin key (ARENA_ADMIN_KEY); participants send a prompt instead",
        413: "REJECTED  file too large",
        429: f"WAIT      too many uploads; retry in {headers.get('Retry-After', headers.get('retry-after', '?'))}s",
    }.get(status, f"REJECTED  (HTTP {status})")
    errors = body.get("errors") or ([body["error"]] if body.get("error") else [])
    return [headline, *(f"  - {error}" for error in errors)]


def parse_upload(argv: list[str], environment: dict[str, str]) -> Upload | None:
    """Read the file, team, name, admin key and server from the arguments and environment; None on bad usage."""
    parser = argparse.ArgumentParser(prog="submit.py", usage=USAGE, add_help=False)
    parser.add_argument("file", nargs="?")
    parser.add_argument("--team", default=environment.get("TEAM", ""))
    parser.add_argument("--name", default=environment.get("NAME", ""))
    parser.add_argument("-h", "--help", action="store_true")
    arguments, unknown = parser.parse_known_args(argv[1:])
    if arguments.help or unknown or not arguments.file:
        return None
    return Upload(
        path=Path(arguments.file),
        team=arguments.team.strip(),
        name=arguments.name.strip(),
        admin_key=environment.get("ARENA_ADMIN_KEY", "").strip(),
        arena_url=environment.get("ARENA_URL", "").strip(),
    )


def main(argv: list[str]) -> int:
    upload = parse_upload(argv, dict(os.environ))
    if upload is None:
        print(USAGE, file=sys.stderr)
        return 2
    if not (upload.team and upload.name and upload.admin_key and upload.arena_url):
        print("set TEAM, NAME, ARENA_ADMIN_KEY and ARENA_URL\n" + USAGE, file=sys.stderr)
        return 2
    if not upload.path.is_file():
        print(f"no such file: {upload.path}", file=sys.stderr)
        return 2
    try:
        status, body, headers = submit(upload)
    except (urllib.error.URLError, OSError) as error:
        print(f"could not reach {upload.arena_url}: {error}", file=sys.stderr)
        return 1
    print("\n".join(verdict_lines(status, body, headers)))
    return 0 if status == 200 and body.get("status") == "accepted" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
