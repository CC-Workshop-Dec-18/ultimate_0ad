from __future__ import annotations

import json
from pathlib import Path

from arena.models import SCHEMA_BUILDERS
from arena.schemas import export_schemas, schema_for

SCHEMAS = Path("arena/schemas")


def test_checked_in_schemas_match_models() -> None:
    for name in SCHEMA_BUILDERS:
        path = SCHEMAS / f"{name}.json"
        assert path.is_file(), name
        on_disk = json.loads(path.read_text(encoding="utf-8"))
        assert on_disk == schema_for(name)


def test_export_to_fresh_dir(tmp_path: Path) -> None:
    written = export_schemas(tmp_path)
    assert set(written) == set(SCHEMA_BUILDERS)
    assert (tmp_path / "team_state.json").is_file()
    event = json.loads((tmp_path / "event.json").read_text())
    assert "properties" in event or "$defs" in event
    assert (tmp_path / "order.json").is_file()
