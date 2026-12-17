"""CLI: python -m runner --config match/two.json --fake --steps 40"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace
from pathlib import Path

from runner.manager import MatchManager, configs_from_dir, configs_from_paths


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="runner", description="Arena match runner (WS2)")
    parser.add_argument("--config", action="append", default=[], help="match JSON (repeatable)")
    parser.add_argument("--match-dir", default="", help="load every *.json in this directory")
    parser.add_argument("--fake", action="store_true", help="use FakeGame even if 0 A.D. is present")
    parser.add_argument("--steps", type=int, default=None, help="stop after N engine steps")
    parser.add_argument("--speed", type=float, default=None, help="override match speed")
    parser.add_argument("--port", type=int, default=6000, help="first game HTTP port")
    parser.add_argument("--publish-port", type=int, default=8100, help="first snapshot port")
    parser.add_argument("--admin-port", type=int, default=8200)
    parser.add_argument("--no-http", action="store_true", help="do not bind publish/admin sockets")
    parser.add_argument(
        "--keep-ports",
        action="store_true",
        help="do not reassign game/publish ports to 6000+N / 8100+N",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    paths = list(args.config)
    if args.match_dir:
        configs = configs_from_dir(args.match_dir)
    elif paths:
        configs = configs_from_paths(paths)
    else:
        default = Path(__file__).resolve().parent.parent / "match" / "two.json"
        if not default.is_file():
            print("no match config given and match/two.json missing", file=sys.stderr)
            return 2
        configs = configs_from_paths([default])

    if args.speed is not None:
        configs = [replace(config, speed=args.speed) for config in configs]

    http = not args.no_http
    manager = MatchManager(
        configs,
        force_fake=args.fake,
        base_game_port=args.port,
        base_publish_port=args.publish_port,
        assign_ports=len(configs) > 1 and not args.keep_ports,
        enable_publish=http,
        enable_admin=http,
        admin_port=args.admin_port,
    )
    try:
        results = manager.run_all(max_steps=args.steps, join=True)
    finally:
        manager.close()
    print(json.dumps(results, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
