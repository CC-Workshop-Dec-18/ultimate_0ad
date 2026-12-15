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


def cmd_ingest(args: argparse.Namespace) -> int:
    conn = _db(args)
    try:
        arena_db.migrate(conn)
        result = arena_ingest.ingest_game(
            conn, args.scratch, kind=args.kind, tournament_id=args.tournament,
            job_id=args.job, pairing_id=args.pairing, ended_by=args.ended_by, round_n=args.round,
        )
        build = arena_public.build_public_db(conn, args.public) if args.public else None
    finally:
        conn.close()
    state = "ingested" if result.ingested else "already ingested"
    print(f"{state} {result.match_id} (public revision {result.public_revision})")
    if build:
        print(f"public db {build.path}: {build.counts}")
    return 0


def cmd_public_build(args: argparse.Namespace) -> int:
    conn = _db(args)
    try:
        build = arena_public.build_public_db(conn, args.out)
    finally:
        conn.close()
    print(f"public db {build.path} revision {build.revision}: {build.counts}")
    return 0


def cmd_tournament(args: argparse.Namespace) -> int:
    conn = _db(args)
    try:
        arena_db.migrate(conn)
        if args.tournament_cmd == "status":
            t = arena_tournament.load(conn, args.id) if args.id else arena_tournament.current(conn)
            print("no tournament" if t is None else json.dumps(
                {"id": t.id, "name": t.name, "status": t.status,
                 "rounds": [(r.n, r.status) for r in t.rounds]}))
            return 0 if t else 1
        settings = arena_tournament.TournamentSettings(
            max_rounds=args.rounds, max_sim_seconds=args.max_sim_seconds, seeds_per_pair=args.seeds,
        ) if args.tournament_cmd == "create" else None
        try:
            t = arena_tournament.apply(conn, args.tournament_cmd, args.id, name=getattr(args, "name", ""), settings=settings)
        except arena_tournament.TransitionError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        arena_ingest.bump_public_revision(conn)
        conn.commit()
        if args.public:
            arena_public.build_public_db(conn, args.public)
    finally:
        conn.close()
    print(f"{t.id}: {t.status}, rounds {[(r.n, r.status) for r in t.rounds]}")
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


def cmd_history_record(args: argparse.Namespace) -> int:
    conn = _db(args)
    try:
        rec = arena_history.record_match(conn, args.match, round_n=args.round)
    finally:
        conn.close()
    print(f"recorded {rec.id}: round={rec.round} duration={rec.duration_s:g}s teams={len(rec.results)}")
    return 0


def cmd_history_seed_demo(args: argparse.Namespace) -> int:
    from arena.history_demo import seed_demo_league

    conn = _db(args)
    try:
        arena_db.migrate(conn)
        ids = seed_demo_league(conn)
    finally:
        conn.close()
    print(f"seeded demo league into {args.db}: {', '.join(ids)}")
    return 0


def cmd_history_briefing(args: argparse.Namespace) -> int:
    from arena.briefing import build_briefing, latest_round

    conn = _db(args)
    try:
        records = arena_history.load_ended_records(conn)
    finally:
        conn.close()
    round_n = args.round if args.round is not None else latest_round(records)
    brief = None if round_n is None else build_briefing(args.team, records, round_n)
    if brief is None:
        print(f"no ended matches for {args.team} in round {round_n}", file=sys.stderr)
        return 1
    print(json.dumps(arena_history.to_json(brief), indent=2))
    return 0


def cmd_history_reveal(args: argparse.Namespace) -> int:
    conn = _db(args)
    try:
        arena_history.set_revealed(conn, not args.hide)
    finally:
        conn.close()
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

    p_in = sub.add_parser("ingest", parents=[parent], help="copy one ended scratch game into the main DB")
    p_in.add_argument("--scratch", required=True, help="the game's own arena.db")
    p_in.add_argument("--kind", choices=("live", "headless"), default="headless")
    p_in.add_argument("--tournament", default="default")
    p_in.add_argument("--job", default=None)
    p_in.add_argument("--pairing", default=None)
    p_in.add_argument("--ended-by", choices=("win", "cap"), default=None)
    p_in.add_argument("--round", type=int, default=None)
    p_in.add_argument("--public", default=None, help="rebuild this arena_public.db afterwards")
    p_in.set_defaults(func=cmd_ingest)

    p_pub = sub.add_parser("public", help="arena_public.db for team queries")
    pub_sub = p_pub.add_subparsers(dest="public_cmd", required=True)
    p_pb = pub_sub.add_parser("build", parents=[parent], help="rebuild arena_public.db")
    p_pb.add_argument("--out", default="data/arena_public.db")
    p_pb.set_defaults(func=cmd_public_build)

    p_tn = sub.add_parser("tournament", help="create, start, advance and end a tournament")
    tn_sub = p_tn.add_subparsers(dest="tournament_cmd", required=True)
    for name in ("create", "start", "next", "end", "status"):
        sp = tn_sub.add_parser(name, parents=[parent])
        sp.add_argument("--id", default="" if name == "status" else None, required=name != "status")
        sp.add_argument("--public", default=None, help="rebuild this arena_public.db afterwards")
        if name == "create":
            sp.add_argument("--name", default="")
            sp.add_argument("--rounds", type=int, default=3)
            sp.add_argument("--max-sim-seconds", type=int, default=800)
            sp.add_argument("--seeds", type=int, default=2)
        sp.set_defaults(func=cmd_tournament)

    p_hist = sub.add_parser("history", help="match history for retros")
    h_sub = p_hist.add_subparsers(dest="history_cmd", required=True)
    p_hr = h_sub.add_parser("record", parents=[parent], help="derive and store history for an ended match")
    p_hr.add_argument("--match", required=True)
    p_hr.add_argument("--round", type=int, default=None)
    p_hr.set_defaults(func=cmd_history_record)
    p_hd = h_sub.add_parser("seed-demo", parents=[parent], help="fixture league for screenshots")
    p_hd.set_defaults(func=cmd_history_seed_demo)
    p_hb = h_sub.add_parser("briefing", parents=[parent], help="round briefing JSON for a team")
    p_hb.add_argument("--team", required=True)
    p_hb.add_argument("--round", type=int, default=None)
    p_hb.set_defaults(func=cmd_history_briefing)
    p_hv = h_sub.add_parser("reveal", parents=[parent], help="open strategy views for the final retro")
    p_hv.add_argument("--hide", action="store_true")
    p_hv.set_defaults(func=cmd_history_reveal)

    args = parser.parse_args(argv)
    return args.func(args)
