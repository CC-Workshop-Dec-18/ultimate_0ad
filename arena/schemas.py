"""Export frozen dataclass contracts as JSON Schema documents."""

from __future__ import annotations

import json
from pathlib import Path

from arena.models import SCHEMA_BUILDERS

DEFAULT_DIR = Path(__file__).resolve().parent / "schemas"


def schema_for(name: str) -> dict:
    builder = SCHEMA_BUILDERS[name]
    return builder() if callable(builder) else builder


def export_schemas(out_dir: Path | None = None) -> dict[str, Path]:
    dest = Path(out_dir) if out_dir is not None else DEFAULT_DIR
    dest.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}
    for name in SCHEMA_BUILDERS:
        path = dest / f"{name}.json"
        path.write_text(json.dumps(schema_for(name), indent=2) + "\n", encoding="utf-8")
        written[name] = path
    return written
