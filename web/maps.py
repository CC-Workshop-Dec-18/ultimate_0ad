"""Live map name from the snapshot. Never a hardcoded skirmish id."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Mapping

_FILE = re.compile(r"([^/\\]+?)(?:\.xml)?$", re.I)

# Live 2p map is Mainland Giant; the engine still files it as azure_coast_2p.
NEUTRAL_MAP_NAME = "Map"
ALIASES = {
    "azure_coast_2p": "Mainland Giant",
    "azure_coast": "Mainland Giant",
    "azurecoast2p": "Mainland Giant",
    "azure coast 2p": "Mainland Giant",
    "mainland_giant": "Mainland Giant",
    "mainland giant": "Mainland Giant",
}


@dataclass(frozen=True)
class MapName:
    raw: str
    label: str


def display_map_name(raw: str) -> str:
    """Engine slug or path → human label. Blank is a neutral 'Map', not Giant."""
    text = (raw or "").strip()
    if not text:
        return NEUTRAL_MAP_NAME
    if " " in text and "/" not in text and "\\" not in text and not text.lower().endswith(".xml"):
        aliased = ALIASES.get(text.lower())
        return aliased or text
    base = text.replace("\\", "/")
    m = _FILE.search(base)
    slug = m.group(1) if m else text
    key = re.sub(r"[\s_-]+", "_", slug).strip().lower()
    if key in ALIASES:
        return ALIASES[key]
    titled = re.sub(r"[\s_-]+", " ", slug).strip().title()
    return ALIASES.get(titled.lower(), titled)


def map_name_of(full: Mapping[str, Any] | None) -> str:
    """Whatever the runner called the map, as a human label. Never a slug or blank."""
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
