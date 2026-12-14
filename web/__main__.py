"""python -m web --fake  →  team / spectator / admin on 127.0.0.1:8000."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

# Allow `python web/__main__.py` from the repo root or web/.
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from web.config import ADMIN_KEY, DEMO_TEAMS, SPECTATOR_KEY, Settings  # noqa: E402
from web.app import create_app  # noqa: E402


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

    print("Arena web")
    print(f"  http://{s.web_host}:{s.web_port}")
    print(f"  runner {s.runner_ws}  fake={s.fake_mode}")
    print(f"  spectator  /spectator/{SPECTATOR_KEY.key}")
    print(f"  admin      /admin/{ADMIN_KEY.key}")
    for rec in DEMO_TEAMS:
        print(f"  {rec.name:<10} /t/{rec.key}")

    import uvicorn

    uvicorn.run(create_app(s), host=s.web_host, port=s.web_port, log_level="info")


if __name__ == "__main__":
    main()
