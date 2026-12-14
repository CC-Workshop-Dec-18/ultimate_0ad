"""Live map name from the snapshot. Never a hardcoded skirmish id."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Mapping

_FILE = re.compile(r"([^/\\]+?)(?:\.xml)?$", re.I)


@dataclass(frozen=True)
class MapName:
    raw: str
    label: str


def display_map_name(raw: str) -> str:
    """`mainland_giant` / `maps/…/mainland_giant.xml` → Mainland Giant."""
    text = (raw or "").strip()
    if not text:
        return ""
    if " " in text and "/" not in text and "\\" not in text and not text.lower().endswith(".xml"):
        return text
    base = text.replace("\\", "/")
    m = _FILE.search(base)
    slug = m.group(1) if m else text
    return re.sub(r"[\s_-]+", " ", slug).strip().title()


def map_name_of(full: Mapping[str, Any] | None) -> str:
    """Whatever the runner called the map, as a human label. Empty if unknown."""
    if not full:
        return ""
    blob = full.get("map")
    raw = ""
    if isinstance(blob, str):
        raw = blob
    elif isinstance(blob, Mapping):
        raw = str(blob.get("name") or blob.get("file") or blob.get("id") or "")
    raw = raw or str(full.get("mapName") or full.get("mapFile") or "")
    return display_map_name(raw)
