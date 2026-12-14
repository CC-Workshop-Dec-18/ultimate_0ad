"""``arena`` CLI. Keep ``/evaluate`` out of this surface."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="arena",
        description="Arena tools. Bots import the arena package; they never call this CLI.",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    db = sub.add_parser("db", help="database commands")
    db_sub = db.add_subparsers(dest="db_cmd", required=True)
    migrate = db_sub.add_parser("migrate", help="apply db/migrations/*.sql")
    migrate.add_argument("--db", default="arena.db", help="SQLite path (WAL mode)")

    export = sub.add_parser("export", help="export a finished match (WS6)")
    export.add_argument("--duckdb", action="store_true", help="write Parquet via DuckDB")

    schemas = sub.add_parser("schemas", help="write JSON Schema files for the frozen contracts")
    schemas.add_argument("-o", "--out", default=None, help="output directory")

    args = parser.parse_args(argv)

    if args.cmd == "db" and args.db_cmd == "migrate":
        from db.migrate import migrate as apply_migrations

        apply_migrations(Path(args.db))
        print(f"migrated {args.db}")
        return 0

    if args.cmd == "export":
        print("arena export --duckdb is implemented in WS6", file=sys.stderr)
        return 2

    if args.cmd == "schemas":
        from arena.schemas import export_schemas

        written = export_schemas(Path(args.out) if args.out else None)
        for name, path in written.items():
            print(f"{name}: {path}")
        return 0

    parser.error("unknown command")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
