"""QR codes (segno, no network). The admin may encode anything; everyone else (an <img> sends no Authorization
header) only a URL on the site's own hosts or the Slack invite (`is_public_qr_data`), so /api/qr is no QR service."""

from __future__ import annotations

import io
from collections.abc import Iterable
from urllib.parse import urlsplit

import segno
from fastapi import HTTPException
from fastapi.responses import Response

MAX_QR_CHARS = 512


def svg_bytes(data: str, *, scale: int = 6, border: int = 2) -> bytes:
    if not data or len(data) > MAX_QR_CHARS:
        raise HTTPException(status_code=400, detail="QR data too long")
    qr = segno.make(data, error="m")
    buf = io.BytesIO()
    qr.save(buf, kind="svg", scale=scale, border=border, dark="#1C1C1E", light="#F5F5F5")
    return buf.getvalue()


def svg_response(data: str) -> Response:
    return Response(content=svg_bytes(data), media_type="image/svg+xml")


SITE_HOSTS: tuple[str, ...] = ("arena.gameplan-science.com", "admin.gameplan-science.com")


def host_name(host_header: str) -> str:
    """'arena.example.com:8040' → 'arena.example.com'. Pure."""
    host = str(host_header or "").strip().lower()
    if host.startswith("["):
        return host.split("]")[0] + "]"
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def is_public_qr_data(data: str, request_host: str, slack_url: str = "", hosts: Iterable[str] = SITE_HOSTS) -> bool:
    """True for an http(s) URL on our own hosts (or the request's host), or exactly the Slack invite URL. Pure."""
    if not data or len(data) > MAX_QR_CHARS:
        return False
    if slack_url and data == slack_url:
        return True
    try:
        parts = urlsplit(data)
        hostname = (parts.hostname or "").lower()
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not hostname or parts.username or parts.password:
        return False
    if "admin_key" in parts.fragment or "key=" in parts.query:
        return False  # never a public picture of a key
    allowed = {h.lower() for h in hosts} | ({host_name(request_host)} if request_host else set())
    return hostname in allowed


def png_bytes(data: str, *, scale: int = 10, border: int = 2) -> bytes:
    if not data or len(data) > MAX_QR_CHARS:
        raise HTTPException(status_code=400, detail="QR data too long")
    buf = io.BytesIO()
    segno.make(data, error="m").save(buf, kind="png", scale=scale, border=border, dark="#1C1C1E", light="#FFFFFF")
    return buf.getvalue()
