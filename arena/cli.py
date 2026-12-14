"""CLI: `arena db migrate`, `arena export --duckdb`, replay reconstruct."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from arena import db as arena_db
from arena import export as arena_export
from arena import replay as arena_replay


def _db(args: argparse.Namespace):
    return arena_db.connect(args.db)


def cmd_db_migrate(args: argparse.Namespace) -> int:
    conn = _db(args)
    try:
        applied = arena_db.migrate(conn)
    finally:
        conn.close()
    if applied:
        print(f"applied {len(applied)} migration(s) to {args.db}:")
        for name in applied:
            print(f"  {name}")
    else:
        print(f"{args.db} already up to date")
    return 0


def cmd_db_status(args: argparse.Namespace) -> int:
    path = Path(args.db)
    if not path.exists():
        print(f"{path} does not exist (run: arena db migrate)", file=sys.stderr)
        return 1
    conn = _db(args)
    try:
        mode = arena_db.journal_mode(conn)
        rows = conn.execute(
            "SELECT id, applied_at FROM schema_migrations ORDER BY id"
        ).fetchall()
        print(f"db: {path}")
        print(f"journal_mode: {mode}")
        print("migrations:")
        for row in rows:
            print(f"  {row['id']}  {row['applied_at']}")
        print("tables:")
        for table in arena_db.SCHEMA_TABLES:
            n = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            print(f"  {table}: {n}")
    finally:
        conn.close()
    return 0


def cmd_db_vacuum(args: argparse.Namespace) -> int:
    conn = _db(args)
    try:
        counts = arena_db.vacuum(conn, apply_deletes=args.apply_retention)
    finally:
        conn.close()
    extra = ""
    if args.apply_retention:
        extra = f" retention={counts}"
    print(f"vacuumed {args.db}{extra}")
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    out = Path(args.out)
    conn = _db(args)
    try:
        jsonl_counts = arena_export.export_jsonl(conn, out, match_id=args.match)
    finally:
        conn.close()
    print(f"jsonl: {out} ({sum(jsonl_counts.values())} rows)")
    if not args.duckdb:
        return 0
    try:
        files = arena_export.export_parquet(
            Path(args.db), out, match_id=args.match
        )
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        if args.allow_missing_duckdb:
            print("wrote JSONL only", file=sys.stderr)
            return 0
        return 2
    print(f"parquet: {len(files)} files in {out}")
    for table, path in files.items():
        print(f"  {table}: {path}")
    return 0


def cmd_replay_ingest(args: argparse.Namespace) -> int:
    conn = _db(args)
    try:
        info = arena_replay.attach_engine_replay(conn, args.match, args.path)
    finally:
        conn.close()
    print(json.dumps(info, indent=2))
    return 0


def cmd_replay_reconstruct(args: argparse.Namespace) -> int:
    conn = _db(args)
    try:
        timeline = arena_replay.reconstruct(conn, args.match)
    finally:
        conn.close()
    text = json.dumps(timeline, indent=2, ensure_ascii=False, default=str)
    if args.out in (None, "-"):
        print(text)
    else:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
        print(f"wrote {args.out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="arena",
        description="Arena data CLI (migrate, export, reconstruct)",
    )
    parent = argparse.ArgumentParser(add_help=False)
    parent.add_argument(
        "--db",
        default=str(arena_db.default_db_path()),
        help="SQLite path (default: arena.db or $ARENA_DB)",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    dbp = sub.add_parser("db", help="migrations, status, vacuum")
    db_sub = dbp.add_subparsers(dest="db_cmd", required=True)
    p_mig = db_sub.add_parser("migrate", parents=[parent], help="apply db/migrations")
    p_mig.set_defaults(func=cmd_db_migrate)
    p_st = db_sub.add_parser("status", parents=[parent], help="WAL mode and tables")
    p_st.set_defaults(func=cmd_db_status)
    p_vac = db_sub.add_parser("vacuum", parents=[parent], help="WAL checkpoint + VACUUM")
    p_vac.add_argument(
        "--apply-retention",
        action="store_true",
        help="also delete aged ended-match rows (see db/RETENTION.md)",
    )
    p_vac.set_defaults(func=cmd_db_vacuum)

    p_ex = sub.add_parser("export", parents=[parent], help="write JSONL / Parquet")
    p_ex.add_argument(
        "--duckdb",
        action="store_true",
        help="write Parquet via DuckDB COPY (JSONL is always written)",
    )
    p_ex.add_argument("--out", default="export", help="output directory")
    p_ex.add_argument("--match", default=None, help="limit to one match id")
    p_ex.add_argument(
        "--allow-missing-duckdb",
        action="store_true",
        help="with --duckdb, succeed on JSONL if DuckDB is not installed",
    )
    p_ex.set_defaults(func=cmd_export)

    p_rep = sub.add_parser("replay", help="engine replay + share-out timeline")
    rep_sub = p_rep.add_subparsers(dest="replay_cmd", required=True)
    p_ing = rep_sub.add_parser("ingest", parents=[parent], help="attach 0 A.D. replay dir")
    p_ing.add_argument("--match", required=True)
    p_ing.add_argument("--path", required=True, help="replay directory (commands.txt)")
    p_ing.set_defaults(func=cmd_replay_ingest)
    p_rc = rep_sub.add_parser(
        "reconstruct", parents=[parent], help="timeline JSON from snapshots"
    )
    p_rc.add_argument("--match", required=True)
    p_rc.add_argument("--out", default="-", help="file or - for stdout")
    p_rc.set_defaults(func=cmd_replay_reconstruct)

    args = parser.parse_args(argv)
    return args.func(args)
