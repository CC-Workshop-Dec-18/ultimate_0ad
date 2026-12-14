from __future__ import annotations

from pathlib import Path

from arena.cli import main


def test_migrate_cli(tmp_path: Path, capsys) -> None:
    db = tmp_path / "arena.db"
    assert main(["db", "migrate", "--db", str(db)]) == 0
    assert db.is_file()
    out = capsys.readouterr().out
    assert "migrated" in out


def test_export_is_ws6_stub() -> None:
    assert main(["export", "--duckdb"]) == 2


def test_schemas_cli(tmp_path: Path) -> None:
    assert main(["schemas", "-o", str(tmp_path)]) == 0
    assert (tmp_path / "team_state.json").is_file()
