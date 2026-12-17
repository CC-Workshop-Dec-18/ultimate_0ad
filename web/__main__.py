"""python -m web --fake  →  team / spectator / admin on 127.0.0.1:8000."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from web.app import create_app  # noqa: E402
from web.config import Settings, default_keys_file, load_or_mint_keys  # noqa: E402
from web.keys import by_role, mask  # noqa: E402


def main() -> None:
    p = argparse.ArgumentParser(description="Arena web (WS5)")
    p.add_argument("--host", default=None, help="HTTP bind (default 127.0.0.1)")
    p.add_argument("--port", type=int, default=None)
    p.add_argument("--fake", action="store_true", help="always start the fake publisher on :8100")
    p.add_argument("--no-fake", action="store_true", help="never start a fake; wait for the runner")
    p.add_argument("--runner", default=None, help="runner WebSocket URL (default ws://127.0.0.1:8100)")
    args = p.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    s = Settings()
    keys_path = default_keys_file()
    s.keys = load_or_mint_keys(keys_path, s.key_mode, s.key_prefix)  # type: ignore[arg-type]
    if args.host:
        s.web_host = args.host
    if args.port:
        s.web_port = args.port
    if args.runner:
        s.runner_ws = args.runner
    if args.fake:
        s.fake_mode = "always"
    if args.no_fake:
        s.fake_mode = "never"

    spec = by_role(s, "spectator")
    admin = by_role(s, "admin")
    print("Arena web")
    print(f"  http://{s.web_host}:{s.web_port}")
    print(f"  runner {s.runner_ws}  fake={s.fake_mode}")
    print(f"  keys file {keys_path}  (gitignored, mode 600)")
    if s.key_mode == "workshop":
        print(f"  key mode  workshop: team keys are {s.key_prefix}_<slug> (guessable by design);")
        print("            spectator and admin stay random. Keep the admin URL on this desktop.")
    else:
        print("  key mode  random: every key is a 24-char secret; the URL is the password")
    print("  machine clients: send the key as  X-Team-Key: <key>  (or Authorization: Bearer <key>)")
    # Spectator/admin are the real secrets: print them only to a terminal. Under systemd or
    # nohup, stdout is a log (journald, a file); show a mask and point at the keys file.
    full = sys.stdout.isatty() or os.environ.get("ARENA_PRINT_KEYS", "") == "1"
    for label, rec, path in (("spectator", spec, "spectator"), ("admin", admin, "admin")):
        shown = rec.key if (rec and full) else (mask(rec.key) + f"  (full key in {keys_path})" if rec else "")
        print(f"  {label:<10} /{path}/{shown}")
    for rec in s.keys.values():
        if rec.role == "team":
            print(f"  {rec.name:<10} /t/{rec.key}")
    print("  (logs redact keys; admin/spectator print in full only on a terminal or with ARENA_PRINT_KEYS=1)", flush=True)

    import uvicorn

    uvicorn.run(create_app(s), host=s.web_host, port=s.web_port, log_level="info")


if __name__ == "__main__":
    main()
