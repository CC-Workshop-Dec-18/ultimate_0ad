"""Per-civ unit-kind → template map. Full catalog is generated from /templates in WS3."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

CATALOG_PATH = Path(__file__).resolve().parent / "catalog.json"


@lru_cache(maxsize=1)
def load_catalog() -> dict[str, dict[str, str]]:
    return json.loads(CATALOG_PATH.read_text(encoding="utf-8"))


def resolve_template(civ: str, kind: str) -> str:
    civs = load_catalog()
    if civ not in civs:
        raise KeyError(f"unknown civ {civ!r}")
    if kind not in civs[civ]:
        raise KeyError(f"unknown unit/structure kind {kind!r} for civ {civ!r}")
    return civs[civ][kind]
