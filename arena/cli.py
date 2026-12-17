"""CLI: `arena db migrate`, `arena export --duckdb`, replay reconstruct."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from arena import db as arena_db
from arena import export as arena_export
from arena import history_db as arena_history
from arena import ingest as arena_ingest
from arena import public_db as arena_public
from arena import tournament as arena_tournament
from arena import replay as arena_replay


def _connect(args: argparse.Namespace):
    """Open the database named by ``--db``."""
    return arena_db.connect(args.db)


def cmd_db_migrate(args: argparse.Namespace) -> int:
    connection = _connect(args)
    try:
        applied = arena_db.migrate(connection)
    finally:
        connection.close()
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
    connection = _connect(args)
    try:
        mode = arena_db.journal_mode(connection)
        rows = connection.execute(
            "SELECT id, applied_at FROM schema_migrations ORDER BY id"
        ).fetchall()
        print(f"db: {path}")
        print(f"journal_mode: {mode}")
        print("migrations:")
        for row in rows:
            print(f"  {row['id']}  {row['applied_at']}")
        print("tables:")
        for table in arena_db.SCHEMA_TABLES:
            row_count = connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            print(f"  {table}: {row_count}")
    finally:
        connection.close()
    return 0


def cmd_db_vacuum(args: argparse.Namespace) -> int:
    connection = _connect(args)
    try:
        counts = arena_db.vacuum(connection, apply_deletes=args.apply_retention)
    finally:
        connection.close()
    extra = ""
    if args.apply_retention:
        extra = f" retention={counts}"
    print(f"vacuumed {args.db}{extra}")
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    output_dir = Path(args.out)
    connection = _connect(args)
    try:
        jsonl_counts = arena_export.export_jsonl(connection, output_dir, match_id=args.match)
    finally:
        connection.close()
    print(f"jsonl: {output_dir} ({sum(jsonl_counts.values())} rows)")
    if not args.duckdb:
        return 0
    try:
        files = arena_export.export_parquet(
            Path(args.db), output_dir, match_id=args.match
        )
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        if args.allow_missing_duckdb:
            print("wrote JSONL only", file=sys.stderr)
            return 0
        return 2
    print(f"parquet: {len(files)} files in {output_dir}")
    for table, path in files.items():
        print(f"  {table}: {path}")
    return 0


def cmd_ingest(args: argparse.Namespace) -> int:
    connection = _connect(args)
    try:
        arena_db.migrate(connection)
        result = arena_ingest.ingest_game(
            connection, args.scratch, kind=args.kind, tournament_id=args.tournament,
            job_id=args.job, pairing_id=args.pairing, ended_by=args.ended_by, round_n=args.round,
        )
        build = arena_public.build_public_db(connection, args.public) if args.public else None
    finally:
        connection.close()
    state = "ingested" if result.ingested else "already ingested"
    print(f"{state} {result.match_id} (public revision {result.public_revision})")
    if build:
        print(f"public db {build.path}: {build.counts}")
    return 0


def cmd_public_build(args: argparse.Namespace) -> int:
    connection = _connect(args)
    try:
        build = arena_public.build_public_db(connection, args.out)
    finally:
        connection.close()
    print(f"public db {build.path} revision {build.revision}: {build.counts}")
    return 0


def cmd_tournament(args: argparse.Namespace) -> int:
    connection = _connect(args)
    try:
        arena_db.migrate(connection)
        if args.tournament_cmd == "status":
            tournament = (
                arena_tournament.load(connection, args.id) if args.id else arena_tournament.current(connection)
            )
            print("no tournament" if tournament is None else json.dumps(
                {"id": tournament.id, "name": tournament.name, "status": tournament.status,
                 "rounds": [(round_.n, round_.status) for round_ in tournament.rounds]}))
            return 0 if tournament else 1
        settings = arena_tournament.TournamentSettings(
            max_rounds=args.rounds, max_sim_seconds=args.max_sim_seconds, seeds_per_pair=args.seeds,
        ) if args.tournament_cmd == "create" else None
        try:
            tournament = arena_tournament.apply(connection, args.tournament_cmd, args.id, name=getattr(args, "name", ""), settings=settings)
        except arena_tournament.TransitionError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        arena_ingest.bump_public_revision(connection)
        connection.commit()
        if args.public:
            arena_public.build_public_db(connection, args.public)
    finally:
        connection.close()
    rounds = [(round_.n, round_.status) for round_ in tournament.rounds]
    print(f"{tournament.id}: {tournament.status}, rounds {rounds}")
    return 0


def cmd_replay_ingest(args: argparse.Namespace) -> int:
    connection = _connect(args)
    try:
        info = arena_replay.attach_engine_replay(connection, args.match, args.path)
    finally:
        connection.close()
    print(json.dumps(info, indent=2))
    return 0


def cmd_replay_reconstruct(args: argparse.Namespace) -> int:
    connection = _connect(args)
    try:
        timeline = arena_replay.reconstruct(connection, args.match)
    finally:
        connection.close()
    text = json.dumps(timeline, indent=2, ensure_ascii=False, default=str)
    if args.out in (None, "-"):
        print(text)
    else:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
        print(f"wrote {args.out}")
    return 0


def cmd_history_record(args: argparse.Namespace) -> int:
    connection = _connect(args)
    try:
        record = arena_history.record_match(connection, args.match, round_n=args.round)
    finally:
        connection.close()
    print(f"recorded {record.id}: round={record.round} duration={record.duration_s:g}s teams={len(record.results)}")
    return 0


def cmd_history_seed_demo(args: argparse.Namespace) -> int:
    from arena.history_demo import seed_demo_league

    connection = _connect(args)
    try:
        arena_db.migrate(connection)
        ids = seed_demo_league(connection)
    finally:
        connection.close()
    print(f"seeded demo league into {args.db}: {', '.join(ids)}")
    return 0


def cmd_history_briefing(args: argparse.Namespace) -> int:
    from arena.briefing import build_briefing, latest_round

    connection = _connect(args)
    try:
        records = arena_history.load_ended_records(connection)
    finally:
        connection.close()
    round_n = args.round if args.round is not None else latest_round(records)
    brief = None if round_n is None else build_briefing(args.team, records, round_n)
    if brief is None:
        print(f"no ended matches for {args.team} in round {round_n}", file=sys.stderr)
        return 1
    print(json.dumps(arena_history.to_json(brief), indent=2))
    return 0


def cmd_history_reveal(args: argparse.Namespace) -> int:
    connection = _connect(args)
    try:
        arena_history.set_revealed(connection, not args.hide)
    finally:
        connection.close()
    print("final retro " + ("hidden" if args.hide else "revealed"))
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
    commands = parser.add_subparsers(dest="cmd", required=True)

    db_parser = commands.add_parser("db", help="migrations, status, vacuum")
    db_commands = db_parser.add_subparsers(dest="db_cmd", required=True)
    migrate_parser = db_commands.add_parser("migrate", parents=[parent], help="apply db/migrations")
    migrate_parser.set_defaults(func=cmd_db_migrate)
    status_parser = db_commands.add_parser("status", parents=[parent], help="WAL mode and tables")
    status_parser.set_defaults(func=cmd_db_status)
    vacuum_parser = db_commands.add_parser("vacuum", parents=[parent], help="WAL checkpoint + VACUUM")
    vacuum_parser.add_argument(
        "--apply-retention",
        action="store_true",
        help="also delete aged ended-match rows (see db/RETENTION.md)",
    )
    vacuum_parser.set_defaults(func=cmd_db_vacuum)

    export_parser = commands.add_parser("export", parents=[parent], help="write JSONL / Parquet")
    export_parser.add_argument(
        "--duckdb",
        action="store_true",
        help="write Parquet via DuckDB COPY (JSONL is always written)",
    )
    export_parser.add_argument("--out", default="export", help="output directory")
    export_parser.add_argument("--match", default=None, help="limit to one match id")
    export_parser.add_argument(
        "--allow-missing-duckdb",
        action="store_true",
        help="with --duckdb, succeed on JSONL if DuckDB is not installed",
    )
    export_parser.set_defaults(func=cmd_export)

    replay_parser = commands.add_parser("replay", help="engine replay + share-out timeline")
    replay_commands = replay_parser.add_subparsers(dest="replay_cmd", required=True)
    replay_ingest_parser = replay_commands.add_parser("ingest", parents=[parent], help="attach 0 A.D. replay dir")
    replay_ingest_parser.add_argument("--match", required=True)
    replay_ingest_parser.add_argument("--path", required=True, help="replay directory (commands.txt)")
    replay_ingest_parser.set_defaults(func=cmd_replay_ingest)
    reconstruct_parser = replay_commands.add_parser(
        "reconstruct", parents=[parent], help="timeline JSON from snapshots"
    )
    reconstruct_parser.add_argument("--match", required=True)
    reconstruct_parser.add_argument("--out", default="-", help="file or - for stdout")
    reconstruct_parser.set_defaults(func=cmd_replay_reconstruct)

    ingest_parser = commands.add_parser("ingest", parents=[parent], help="copy one ended scratch game into the main DB")
    ingest_parser.add_argument("--scratch", required=True, help="the game's own arena.db")
    ingest_parser.add_argument("--kind", choices=("live", "headless"), default="headless")
    ingest_parser.add_argument("--tournament", default="default")
    ingest_parser.add_argument("--job", default=None)
    ingest_parser.add_argument("--pairing", default=None)
    ingest_parser.add_argument("--ended-by", choices=("win", "cap"), default=None)
    ingest_parser.add_argument("--round", type=int, default=None)
    ingest_parser.add_argument("--public", default=None, help="rebuild this arena_public.db afterwards")
    ingest_parser.set_defaults(func=cmd_ingest)

    public_parser = commands.add_parser("public", help="arena_public.db for team queries")
    public_commands = public_parser.add_subparsers(dest="public_cmd", required=True)
    public_build_parser = public_commands.add_parser("build", parents=[parent], help="rebuild arena_public.db")
    public_build_parser.add_argument("--out", default="data/arena_public.db")
    public_build_parser.set_defaults(func=cmd_public_build)

    tournament_parser = commands.add_parser("tournament", help="create, start, advance and end a tournament")
    tournament_commands = tournament_parser.add_subparsers(dest="tournament_cmd", required=True)
    for name in ("create", "start", "next", "end", "status"):
        command_parser = tournament_commands.add_parser(name, parents=[parent])
        command_parser.add_argument("--id", default="" if name == "status" else None, required=name != "status")
        command_parser.add_argument("--public", default=None, help="rebuild this arena_public.db afterwards")
        if name == "create":
            command_parser.add_argument("--name", default="")
            command_parser.add_argument("--rounds", type=int, default=3)
            command_parser.add_argument("--max-sim-seconds", type=int, default=800)
            command_parser.add_argument("--seeds", type=int, default=2)
        command_parser.set_defaults(func=cmd_tournament)

    history_parser = commands.add_parser("history", help="match history for retros")
    history_commands = history_parser.add_subparsers(dest="history_cmd", required=True)
    record_parser = history_commands.add_parser("record", parents=[parent], help="derive and store history for an ended match")
    record_parser.add_argument("--match", required=True)
    record_parser.add_argument("--round", type=int, default=None)
    record_parser.set_defaults(func=cmd_history_record)
    seed_demo_parser = history_commands.add_parser("seed-demo", parents=[parent], help="fixture league for screenshots")
    seed_demo_parser.set_defaults(func=cmd_history_seed_demo)
    briefing_parser = history_commands.add_parser("briefing", parents=[parent], help="round briefing JSON for a team")
    briefing_parser.add_argument("--team", required=True)
    briefing_parser.add_argument("--round", type=int, default=None)
    briefing_parser.set_defaults(func=cmd_history_briefing)
    reveal_parser = history_commands.add_parser("reveal", parents=[parent], help="open strategy views for the final retro")
    reveal_parser.add_argument("--hide", action="store_true")
    reveal_parser.set_defaults(func=cmd_history_reveal)

    args = parser.parse_args(argv)
    return args.func(args)
