"""Run your bot once on your team's current game state and print its orders. Nothing is sent.

    TEAM=rome python docs/examples/try_bot.py factions/_template/strategy.py

Uses https://arena.gameplan-science.com unless ARENA_URL says otherwise. Run it from the repo
root so `import arena` finds the SDK. Reads are public: no key. Standard library only.
"""

import importlib.util
import json
import os
import sys
import urllib.request
from pathlib import Path
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from arena import View  # noqa: E402


def fetch_state(arena_url: str, team: str) -> dict:
    """Your team's fogged view: GET /api/state?team=<slug>."""
    request = urllib.request.Request(arena_url.rstrip("/") + "/api/state?" + urlencode({"team": team}), headers={"User-Agent": "arena-client"})  # the firewall refuses Python's default user agent
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.load(response)


def load_bot(path: Path):
    spec = importlib.util.spec_from_file_location("bot", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> int:
    if len(sys.argv) != 2 or not os.environ.get("TEAM"):
        print(__doc__.strip().splitlines()[2].strip(), file=sys.stderr)
        return 2
    state = fetch_state(os.environ.get("ARENA_URL", "https://arena.gameplan-science.com"), os.environ["TEAM"])
    view = View.from_state(state)
    orders = load_bot(Path(sys.argv[1])).act(view)
    print(f"game time {view.t:.0f}s · {view.me.civ} · pop {view.me.pop}/{view.me.pop_limit} · {len(orders)} orders")
    for order in orders:
        shown = {name: value for name, value in vars(order).items() if value not in (None, ())}
        if len(shown.get("entities", ())) > 6:
            shown["entities"] = f"{len(shown['entities'])} units"
        print(" ", shown)
    for line in view._logs:
        print("  log:", line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
