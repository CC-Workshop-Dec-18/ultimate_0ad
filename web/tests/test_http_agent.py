"""factions/_template/http_agent.py is a read-only watcher: ?team=<slug> reads, no key, no orders."""

from __future__ import annotations

import importlib.util
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("arena_http_agent", ROOT / "factions" / "_template" / "http_agent.py")
agent = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = agent
spec.loader.exec_module(agent)  # type: ignore[union-attr]


class Reply(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_reader_sends_the_team_in_the_query_and_no_key(monkeypatch):
    seen = []

    def fake_urlopen(request, timeout=10):
        seen.append((request.full_url, request.get_method(), request.header_items()))
        return Reply(json.dumps({"ok": True}).encode())

    monkeypatch.setattr(agent.urllib.request, "urlopen", fake_urlopen)
    reader = agent.ArenaReader(agent.Config("http://arena", "rome"))
    assert reader.get("/api/state") == {"ok": True}
    assert seen[-1][:2] == ("http://arena/api/state?team=rome", "GET")
    assert reader.get("/api/errors", since=3)["ok"]
    assert seen[-1][0] == "http://arena/api/errors?team=rome&since=3"
    # no key header, only a named user agent (the site's firewall refuses Python's default one)
    assert all(dict(headers) == {"User-agent": "arena-client"} for _, _, headers in seen)


def test_watcher_never_posts_orders():
    source = (ROOT / "factions" / "_template" / "http_agent.py").read_text()
    assert "POST" not in source.replace("`POST /api/orders` answers 410", "")
    assert "X-Team-Key" not in source and "TEAM_KEY" not in source


def test_summary_line_is_pure():
    state = {
        "t": 61.4,
        "me": {"res": {"wood": 120.0, "food": 300}, "pop": 12, "popLimit": 20},
        "units": [{"id": 1}, {"id": 2}],
        "buildings": [{"id": 9}],
        "visible_enemies": [{"id": 50}],
    }
    assert agent.summary_line(state) == "t=61s pop=12/20 units=2 buildings=1 enemies_seen=1 food=300 wood=120"
    assert agent.summary_line({}).startswith("t=0s pop=?/?")


def test_new_rejects_only_reports_each_reject_once():
    errors = [{"id": 4, "kind": "order", "text": "gather 77: unknown node"}, {"id": 5, "kind": "bot", "text": "timeout"}]
    feed, lines = agent.new_rejects(agent.RejectFeed(), errors)
    assert feed.last_seen_id == 5 and lines == ["reject: order gather 77: unknown node", "reject: bot timeout"]
    assert agent.new_rejects(feed, errors) == (feed, [])
