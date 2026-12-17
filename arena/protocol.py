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
    """One frame: 4-byte big-endian length, then compact UTF-8 JSON. No NaN allowed."""
    payload = json.dumps(obj, allow_nan=False, separators=(",", ":")).encode("utf-8")
    if len(payload) > max_bytes:
        raise ProtocolError(f"outbound message too large ({len(payload)} > {max_bytes})")
    return struct.pack(">I", len(payload)) + payload


def write_message(fp: BinaryIO, obj: Any, *, max_bytes: int = MAX_MESSAGE_BYTES) -> None:
    """Encode ``obj`` and write it to ``fp`` as one flushed frame."""
    fp.write(encode_message(obj, max_bytes=max_bytes))
    fp.flush()


def _wait_readable(file_descriptor: int, deadline: float) -> None:
    remaining_s = deadline - time.monotonic()
    if remaining_s <= 0:
        raise ProtocolTimeout("read timed out")
    ready, _, _ = select.select([file_descriptor], [], [], remaining_s)
    if not ready:
        raise ProtocolTimeout("read timed out")


def _read_exact(fp: BinaryIO, byte_count: int, deadline: float | None) -> bytes:
    """Read exactly ``byte_count`` bytes, honouring ``deadline`` (monotonic seconds)."""
    buffer = bytearray()
    try:
        file_descriptor: int | None = fp.fileno()
    except (AttributeError, io.UnsupportedOperation):
        file_descriptor = None
    while len(buffer) < byte_count:
        if file_descriptor is None:
            if deadline is not None and time.monotonic() > deadline:
                raise ProtocolTimeout("read timed out")
            chunk = fp.read(byte_count - len(buffer))
        else:
            if deadline is not None:
                _wait_readable(file_descriptor, deadline)
            chunk = os.read(file_descriptor, byte_count - len(buffer))
        if not chunk:
            raise ProtocolClosed("pipe closed")
        buffer += chunk
    return bytes(buffer)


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
