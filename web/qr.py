"""QR SVG for admin key cards. No network, no secrets in logs."""

from __future__ import annotations

import io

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
