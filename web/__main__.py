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


def startup_banner_lines(settings: Settings, keys_path: Path, show_secrets: bool) -> list[str]:
    """What `python -m web` prints. Spectator/admin keys appear in full only if `show_secrets`."""
    policy = settings.key_policy
    lines = [
        "Arena web",
        f"  http://{settings.web_host}:{settings.web_port}",
        f"  runner {settings.runner_ws}  fake={settings.fake_mode}",
        f"  keys file {keys_path}  (gitignored, mode 600)",
    ]
    if policy.mode == "workshop":
        lines.append(f"  key mode  workshop: team keys are {policy.prefix}_<slug> (guessable by design);")
        lines.append("            spectator and admin stay random. Keep the admin URL on this desktop.")
    else:
        lines.append("  key mode  random: every key is a 24-char secret; the URL is the password")
    lines.append("  machine clients: send the key as  X-Team-Key: <key>  (or Authorization: Bearer <key>)")
    for role in ("spectator", "admin"):
        key_record = by_role(settings, role)
        if key_record is None:
            shown_key = ""
        elif show_secrets:
            shown_key = key_record.key
        else:
            shown_key = mask(key_record.key) + f"  (full key in {keys_path})"
        lines.append(f"  {role:<10} /{role}/{shown_key}")
    for key_record in settings.keys.values():
        if key_record.role == "team":
            lines.append(f"  {key_record.name:<10} /t/{key_record.key}")
    lines.append("  (logs redact keys; admin/spectator print in full only on a terminal or with ARENA_PRINT_KEYS=1)")
    return lines


def main() -> None:
    parser = argparse.ArgumentParser(description="Arena web (WS5)")
    parser.add_argument("--host", default=None, help="HTTP bind (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--fake", action="store_true", help="always start the fake publisher on :8100")
    parser.add_argument("--no-fake", action="store_true", help="never start a fake; wait for the runner")
    parser.add_argument("--runner", default=None, help="runner WebSocket URL (default ws://127.0.0.1:8100)")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = Settings()
    keys_path = default_keys_file()
    settings.keys = load_or_mint_keys(keys_path, settings.key_policy)
    settings.keys_path = keys_path
    if args.host:
        settings.web_host = args.host
    if args.port:
        settings.web_port = args.port
    if args.runner:
        settings.runner_ws = args.runner
    if args.fake:
        settings.fake_mode = "always"
    if args.no_fake:
        settings.fake_mode = "never"

    # Spectator/admin are the real secrets: print them only to a terminal. Under systemd or
    # nohup, stdout is a log (journald, a file); show a mask and point at the keys file.
    show_secrets = sys.stdout.isatty() or os.environ.get("ARENA_PRINT_KEYS", "") == "1"
    print("\n".join(startup_banner_lines(settings, keys_path, show_secrets)), flush=True)

    import uvicorn

    uvicorn.run(create_app(settings), host=settings.web_host, port=settings.web_port, log_level="info")


if __name__ == "__main__":
    main()
