"""factions/_template/http_agent.py sends X-Team-Key and falls back to ?key= once per path."""

from __future__ import annotations

import importlib.util
import io
import json
import sys
import urllib.error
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


def test_header_first_then_query_fallback(monkeypatch):
    seen = []

    def fake_urlopen(req, timeout=10):
        seen.append((req.full_url, req.get_header("X-team-key")))
        if "/api/orders" in req.full_url and "key=" not in req.full_url:
            raise urllib.error.HTTPError(req.full_url, 422, "missing key", {}, io.BytesIO(b"{}"))
        return Reply(json.dumps({"ok": True}).encode())

    monkeypatch.setattr(agent.urllib.request, "urlopen", fake_urlopen)
    agent._QUERY_KEY_PATHS.clear()
    cfg = agent.Config("http://arena", "SECRET")
    assert agent._get(cfg, "/api/state") == {"ok": True}
    assert seen[-1] == ("http://arena/api/state", "SECRET")
    assert agent._post(cfg, "/api/orders", {"orders": []}) == {"ok": True}
    assert seen[-2] == ("http://arena/api/orders", "SECRET")
    assert seen[-1][0] == "http://arena/api/orders?key=SECRET"
    agent._post(cfg, "/api/orders", {"orders": []})
    assert seen[-1][0] == "http://arena/api/orders?key=SECRET"
    assert agent._get(cfg, "/api/errors", since=3)["ok"]
    assert seen[-1][0] == "http://arena/api/errors?since=3"
