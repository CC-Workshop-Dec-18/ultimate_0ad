"""Length-prefixed JSON framing for the bot subprocess protocol.

Each message is ``uint32`` big-endian length + UTF-8 JSON body.
Stdout is protocol-only; bots must use ``view.log`` for feed text.
"""

from __future__ import annotations

import io
import json
import os
import select
import struct
import time
from typing import Any, BinaryIO

MAX_MESSAGE_BYTES = 1_048_576  # 1 MiB hard cap on a single frame


class ProtocolError(Exception):
    """Framing or payload error. The supervisor should kill the bot."""


class ProtocolTimeout(ProtocolError):
    """No complete message arrived within the budget."""


class ProtocolClosed(ProtocolError):
    """The peer closed the pipe."""


def encode_message(obj: Any, *, max_bytes: int = MAX_MESSAGE_BYTES) -> bytes:
    payload = json.dumps(obj, allow_nan=False, separators=(",", ":")).encode("utf-8")
    if len(payload) > max_bytes:
        raise ProtocolError(f"outbound message too large ({len(payload)} > {max_bytes})")
    return struct.pack(">I", len(payload)) + payload


def write_message(fp: BinaryIO, obj: Any, *, max_bytes: int = MAX_MESSAGE_BYTES) -> None:
    data = encode_message(obj, max_bytes=max_bytes)
    fp.write(data)
    fp.flush()


def _wait_readable(fd: int, deadline: float) -> None:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ProtocolTimeout("read timed out")
    ready, _, _ = select.select([fd], [], [], remaining)
    if not ready:
        raise ProtocolTimeout("read timed out")


def _read_exact(fp: BinaryIO, n: int, deadline: float | None) -> bytes:
    buf = bytearray()
    try:
        fd: int | None = fp.fileno()
    except (AttributeError, io.UnsupportedOperation):
        fd = None
    while len(buf) < n:
        if fd is None:
            if deadline is not None and time.monotonic() > deadline:
                raise ProtocolTimeout("read timed out")
            chunk = fp.read(n - len(buf))
        else:
            if deadline is not None:
                _wait_readable(fd, deadline)
            chunk = os.read(fd, n - len(buf))
        if not chunk:
            raise ProtocolClosed("pipe closed")
        buf += chunk
    return bytes(buf)


def read_message(
    fp: BinaryIO,
    *,
    timeout: float | None = None,
    max_bytes: int = MAX_MESSAGE_BYTES,
) -> Any:
    """Read one framed JSON object. ``timeout`` is seconds, or None to block."""
    deadline = None if timeout is None else time.monotonic() + timeout
    header = _read_exact(fp, 4, deadline)
    (length,) = struct.unpack(">I", header)
    if length > max_bytes:
        raise ProtocolError(f"inbound message too large ({length} > {max_bytes})")
    payload = _read_exact(fp, length, deadline)
    try:
        return json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProtocolError(f"invalid JSON: {exc}") from exc
