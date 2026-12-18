"""Public-edge hardening: header keys, per-key rate limits, headers, body caps, role checks."""

from __future__ import annotations

import logging

import pytest

from web.keys import by_role, by_slug
from web.config import KeyRecord
from web.security import (
    Bucket,
    BucketLimit,
    choose_rate_bucket,
    next_bucket,
    rate_policy_from_env,
    retry_after_header_s,
    route_class,
)


def _key(client, slug: str | None = None, role: str = "team") -> str:
    s = client.app.state.settings
    key_record = by_slug(s, slug) if slug else by_role(s, role)
    assert key_record is not None
    return key_record.key


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(client) -> FakeClock:
    fake_clock = FakeClock()
    client.app.state.limiter.clock = fake_clock
    client.app.state.limiter.reset()
    return fake_clock


TEAM_ENDPOINTS = ("/api/state", "/api/errors", "/api/rejects", "/api/logs", "/api/whoami", "/api/submissions")
ADMIN_ENDPOINTS = (
    ("POST", "/api/admin/action/pause"),
    ("GET", "/api/admin/round"),
    ("POST", "/api/admin/round/start"),
    ("POST", "/api/admin/round/cancel"),
    ("POST", "/api/admin/round/open"),
    ("POST", "/api/admin/round/config"),
    ("POST", "/api/admin/member?player=1&name=x"),
)


# ---- token bucket (pure) ----------------------------------------------------


def test_next_bucket_refills_and_reports_retry_after():
    limit = BucketLimit(tokens_per_s=2.0, burst_tokens=3.0)
    bucket: Bucket | None = None
    for _ in range(3):
        decision = next_bucket(bucket, 0.0, limit)
        assert decision.is_allowed
        bucket = decision.bucket
    decision = next_bucket(bucket, 0.0, limit)
    assert not decision.is_allowed and decision.retry_after_s == pytest.approx(0.5)
    assert next_bucket(decision.bucket, 0.5, limit).is_allowed
    assert retry_after_header_s(0.01) == 1 and retry_after_header_s(1.2) == 2


def test_next_bucket_without_refill_says_one_minute():
    limit = BucketLimit(tokens_per_s=0.0, burst_tokens=1.0)
    first = next_bucket(None, 0.0, limit)
    assert first.is_allowed
    assert next_bucket(first.bucket, 100.0, limit).retry_after_s == 60.0


def test_choose_rate_bucket():
    gaul = KeyRecord("k" * 24, "team", "gaul", "Gaul", "#fff", "gaul", 2)
    assert choose_rate_bucket("state", gaul, "1.2.3.4") == ("state", "team:gaul")
    assert choose_rate_bucket("state", None, "1.2.3.4") == ("anon", "ip:1.2.3.4")
    assert choose_rate_bucket("public", gaul, "1.2.3.4") == ("public", "ip:1.2.3.4")


def test_rate_policy_from_env():
    assert rate_policy_from_env({}).is_enabled
    assert not rate_policy_from_env({"ARENA_RATE_LIMITS": "off"}).is_enabled
    doubled = rate_policy_from_env({"ARENA_RATE_SCALE": "2"})
    assert doubled.limits["state"] == BucketLimit(tokens_per_s=10.0, burst_tokens=40.0)


def test_route_classes():
    assert route_class("/api/state") == "state"
    assert route_class("/api/statex") is None
    assert route_class("/api/data/sql") == "data"
    assert route_class("/api/history/briefing") == "history"
    assert route_class("/api/tournament/admin") == "admin"
    assert route_class("/api/tournament") == "history"
    assert route_class("/api/admin/round/start") == "admin"
    assert route_class("/ws") == "ws"
    assert route_class("/static/js/common.js") is None


# ---- keys in headers --------------------------------------------------------


@pytest.mark.parametrize("path", TEAM_ENDPOINTS)
def test_header_and_bearer_keys_work_everywhere(client, clock, path):
    k = _key(client, "gaul")
    assert client.get(path, headers={"X-Team-Key": k}).status_code == 200
    assert client.get(path, headers={"Authorization": f"Bearer {k}"}).status_code == 200
    # ?key= is still accepted as the fallback (pages, WebSocket, old clients).
    assert client.get(path, params={"key": k}).status_code == 200


@pytest.mark.parametrize("path", TEAM_ENDPOINTS + ("/api/history/matches", "/api/history/briefing", "/api/tournament", "/api/data/schema"))
def test_reads_need_no_key(client, clock, path):
    """No team secrets: a read with no key, or a key no one has, is answered, never 403."""
    answered = (200, 400, 404, 503)  # 400: which team? 404/503: nothing there yet. Never 403.
    for headers in ({}, {"X-Team-Key": "ccworkshop_nobody"}):
        assert client.get(path, headers=headers).status_code in answered, (path, headers)
    assert client.get(path, params={"team": "gaul"}).status_code in answered, path


@pytest.mark.parametrize("method,path", ADMIN_ENDPOINTS)
def test_team_and_spectator_keys_cannot_do_admin_actions(client, clock, method, path):
    for k in (_key(client, "gaul"), _key(client, role="spectator"), ""):
        r = client.request(method, path, headers={"X-Team-Key": k} if k else {})
        assert r.status_code == 403, (path, r.status_code)


def test_tournament_admin_needs_admin(client, clock):
    r = client.post("/api/tournament/admin", json={"action": "create", "id": "t1"}, headers={"X-Team-Key": _key(client, "gaul")})
    assert r.status_code == 403


def test_admin_header_key_works(client, clock):
    admin = _key(client, role="admin")
    assert client.get("/api/admin/round", headers={"Authorization": f"Bearer {admin}"}).status_code == 200


def test_team_a_cannot_read_team_b(client, clock):
    sparta, gaul = _key(client, "sparta"), _key(client, "gaul")
    st = client.get("/api/state", headers={"X-Team-Key": sparta}).json()
    assert st["role"] == "team"
    blob = str(st)
    assert gaul not in blob and sparta not in blob  # no keys at all in a team view
    assert "teams" not in st or all("key" not in t for t in st.get("teams") or [])
    # Asking for another team's private data returns your own (or nothing).
    subs = client.get("/api/submissions", params={"team": "gaul"}, headers={"X-Team-Key": sparta}).json()
    assert subs["scope"] == "own"
    assert all(s.get("team") in (None, "sparta") for s in subs["submissions"])
    brief = client.get("/api/history/briefing", params={"team": "gaul"}, headers={"X-Team-Key": sparta})
    assert "gaul" not in str(brief.json().get("team", ""))
    errs = client.get("/api/errors", headers={"X-Team-Key": sparta}).json()
    assert all(e.get("team") in (None, "sparta") for e in errs.get("rejects", []) + errs.get("errors", []))
    # A team key never opens the spectator/admin/QR views that list keys.
    assert client.get("/api/qr", params={"data": "x"}, headers={"X-Team-Key": sparta}).status_code == 400  # not a link to this site


def test_websocket_header_key_and_rejects_bad_key(client, clock):
    k = _key(client, "gaul")
    with client.websocket_connect("/ws", headers={"X-Team-Key": k}) as ws:
        msg = ws.receive_json()
        assert msg.get("role") == "team"
    with client.websocket_connect("/ws") as ws:
        assert ws.receive_json()["role"] == "spectator"  # the public live map


# ---- rate limits ------------------------------------------------------------


@pytest.mark.parametrize(
    "path,burst",
    [("/api/state", 20), ("/api/errors", 10), ("/api/rejects", 10), ("/api/history/matches", 30), ("/api/data/schema", 40)],
)
def test_rate_limit_429_with_retry_after(client, clock, path, burst):
    k = _key(client, "gaul")
    codes = [client.get(path, headers={"X-Team-Key": k}).status_code for _ in range(burst)]
    assert 429 not in codes
    r = client.get(path, headers={"X-Team-Key": k})
    assert r.status_code == 429
    assert int(r.headers["retry-after"]) >= 1
    # Per key: another team is unaffected; time refills the bucket.
    assert client.get(path, headers={"X-Team-Key": _key(client, "rome")}).status_code != 429
    clock.now += 60
    assert client.get(path, headers={"X-Team-Key": k}).status_code != 429


def test_admin_endpoints_are_rate_limited(client, clock):
    admin = _key(client, role="admin")
    codes = [client.get("/api/admin/round", headers={"X-Team-Key": admin}).status_code for _ in range(41)]
    assert codes[-1] == 429 and 429 not in codes[:40]


def test_websocket_connects_are_rate_limited(client, clock):
    from starlette.websockets import WebSocketDisconnect

    k = _key(client, "gaul")
    for _ in range(10):
        with client.websocket_connect("/ws", headers={"X-Team-Key": k}) as ws:
            ws.receive_json()
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws", headers={"X-Team-Key": k}) as ws:
            ws.receive_json()


def test_keyless_reads_are_limited_per_ip_with_room_for_a_whole_room(client, clock):
    from web.security import ANONYMOUS_CLASS, DEFAULT_LIMITS

    burst = int(DEFAULT_LIMITS[ANONYMOUS_CLASS].burst_tokens)
    assert burst >= 200  # ~40 people behind one address
    codes = [client.get("/api/state", params={"team": "gaul"}).status_code for _ in range(burst + 1)]
    assert codes[:burst] == [200] * burst and codes[burst] == 429
    other_room = client.get("/api/state", headers={"CF-Connecting-IP": "198.51.100.9"})
    assert other_room.status_code == 200


def test_replay_downloads_are_limited_per_ip():
    from web.security import DEFAULT_LIMITS, PER_IP_CLASSES, route_class

    assert route_class("/api/replays/R1-M1.zip") == "replay" and "replay" in PER_IP_CLASSES
    assert DEFAULT_LIMITS["replay"].tokens_per_s <= 0.5


def test_wrong_admin_keys_ten_a_minute_per_ip_then_a_five_minute_block(client, clock):
    """The admin key is the only secret left: guessing it is slowed on admin paths, nowhere else."""
    codes = [client.get("/api/admin/round", headers={"X-Team-Key": f"guess-{i:04d}"}).status_code for i in range(11)]
    assert codes == [403] * 10 + [429]
    refused = client.get("/admin/guess-0099")  # admin page paths count too
    body = refused.json()
    assert refused.status_code == 429 and "too many wrong admin keys" in body["error"] and "0099" not in refused.text
    assert 299 <= body["retry_after"] <= 300 and int(refused.headers["retry-after"]) >= 299
    # Public reads from the same address are not blocked, whatever key they carry.
    assert client.get("/api/state", headers={"X-Team-Key": "guess-0100"}).status_code == 200
    assert client.get("/t/guess-0101").status_code == 404
    # The real admin key from the same address is never slowed.
    assert client.get("/api/admin/round", headers={"X-Team-Key": _key(client, role="admin")}).status_code == 200
    clock.now += 299  # still blocked a second before the 5 minutes end
    assert client.get("/api/admin/round", headers={"X-Team-Key": "guess-0102"}).status_code == 429
    clock.now += 2  # the block is over: ten fresh tries
    assert client.get("/api/admin/round", headers={"X-Team-Key": "guess-0103"}).status_code == 403


def test_wrong_keys_spread_over_time_are_not_blocked():
    from web.security import next_wrong_key

    record, now = None, 0.0
    for _ in range(40):  # one wrong key every 7 s: under 10 in any minute
        record, decision = next_wrong_key(record, now)
        assert decision.is_allowed
        now += 7.0
    for _ in range(10):
        record, decision = next_wrong_key(record, now)
    assert not decision.is_allowed and decision.retry_after_s == 300.0


# ---- headers, size caps, docs ------------------------------------------------


def test_security_headers_and_no_store(client, clock):
    k = _key(client, "gaul")
    r = client.get("/team/gaul")
    h = r.headers
    assert h["x-content-type-options"] == "nosniff"
    assert h["referrer-policy"] == "no-referrer"
    assert h["x-frame-options"] == "SAMEORIGIN"  # /spectate frames /rounds/<n>; no other site may frame us
    assert "frame-ancestors 'self'" in h["content-security-policy"]
    assert "script-src 'self' 'unsafe-inline' https://static.cloudflareinsights.com" in h["content-security-policy"]  # the analytics beacon
    assert h["cache-control"] == "no-store"
    assert client.get("/api/state", headers={"X-Team-Key": k}).headers["cache-control"] == "no-store"
    assert "access-control-allow-origin" not in client.get("/api/state", headers={"X-Team-Key": k, "Origin": "https://evil.example"}).headers


def test_body_cap_413(client, clock):
    admin = _key(client, role="admin")
    big = "x" * (70 * 1024)
    r = client.post("/api/data/sql", content=big, headers={"X-Team-Key": admin, "Content-Type": "application/json"})
    assert r.status_code == 413


def test_docs_pages_allow_only_the_pinned_cdn(client):
    from web.security import CSP

    for path in ("/docs", "/redoc"):
        response = client.get(path)
        assert response.status_code == 200
        policy = response.headers["content-security-policy"]
        assert "https://cdn.jsdelivr.net" in policy and "frame-ancestors 'none'" in policy
    assert "cdn.jsdelivr.net" not in client.get("/api/health").headers["content-security-policy"]
    assert client.get("/api/health").headers["content-security-policy"] == CSP


def test_keys_never_in_access_logs(client, clock, caplog):
    from web.keys import install_redaction

    install_redaction(client.app.state.settings)
    admin = _key(client, role="admin")
    team = _key(client, "gaul")
    logger = logging.getLogger("uvicorn.access")
    with caplog.at_level(logging.INFO, logger="uvicorn.access"):
        logger.info('%s - "%s %s HTTP/%s" %d', "127.0.0.1:1", "GET", f"/api/state?key={team}", "1.1", 200)
        logger.info('%s - "%s %s HTTP/%s" %d', "127.0.0.1:1", "GET", f"/admin/{admin}", "1.1", 200)
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        logging.getLogger("uvicorn.error").info('%s - "WebSocket %s" [accepted]', "127.0.0.1:1", f"/ws?key={admin}")
    assert admin not in caplog.text and team not in caplog.text


@pytest.mark.parametrize("action", ["bench-x", "restore-", "starter-1e9", "bench-99"])
def test_malformed_admin_actions_are_400_not_500(client, clock, action):
    admin = _key(client, role="admin")
    assert client.post(f"/api/admin/action/{action}", headers={"X-Team-Key": admin}).status_code == 400


def test_admin_member_fields_bounded(client, clock):
    admin = _key(client, role="admin")
    h = {"X-Team-Key": admin}
    assert client.post("/api/admin/member", params={"player": 1, "name": "x" * 65}, headers=h).status_code == 400
    assert client.post("/api/admin/member", params={"player": 99, "name": "x"}, headers=h).status_code == 400
    assert client.post("/api/admin/member", params={"player": 1, "name": "Ada"}, headers=h).status_code == 200


def test_cross_site_write_refusal():
    from web.security import cross_site_write_refusal

    evil = {"origin": "https://evil.example", "host": "arena.example"}
    assert cross_site_write_refusal("POST", evil)
    assert cross_site_write_refusal("PATCH", {"sec-fetch-site": "cross-site", "host": "arena.example"})
    assert cross_site_write_refusal("POST", {"origin": "null", "host": "arena.example"})
    assert cross_site_write_refusal("GET", evil) is None
    assert cross_site_write_refusal("POST", {"origin": "https://arena.example", "host": "arena.example"}) is None
    assert cross_site_write_refusal("POST", {"host": "arena.example"}) is None  # curl, agents
    assert cross_site_write_refusal("POST", {"origin": "https://arena.example", "host": "127.0.0.1:8000", "x-forwarded-host": "arena.example"}) is None


def test_cross_site_post_with_a_query_key_is_refused(client):
    response = client.post("/api/orders?key=ccworkshop_gaul", content=b"{}", headers={"Content-Type": "text/plain", "Origin": "https://evil.example"})
    assert response.status_code == 403


def test_admin_lobby_escapes_every_value():
    """Security pass, Dec 17: the admin lobby table put names, members and keys into innerHTML raw."""
    import re
    from pathlib import Path

    source = (Path(__file__).resolve().parents[1] / "static" / "js" / "admin.js").read_text()
    lobby = source[source.index("function table(s)"):source.index("function qrs(")]
    unescaped_scan = re.sub(r"esc\(`[^`]*`\)", "", lobby)  # a template literal passed to esc() whole
    constant_choice = re.compile(r'^t\.\w+ \? "[^"]*" : "[^"]*"$')  # flag ? "fixed" : "text"
    raw = [
        found for found in re.findall(r"\$\{([^}]*)\}", unescaped_scan)
        if not found.startswith("esc(") and found not in ("members", "bot") and not constant_choice.match(found)
    ]
    assert raw == [], raw
    assert "esc(`${t.bot.status}" in lobby


def test_join_polling_has_its_own_per_ip_class():
    """Dec 17: everyone in the room polls GET /api/join from one address while picking a team."""
    from web.security import DEFAULT_LIMITS, route_class

    assert route_class("/api/join") == "join"
    assert choose_rate_bucket("join", None, "1.2.3.4") == ("join", "ip:1.2.3.4")
    room_polls_per_s = 40 / 5.0
    assert DEFAULT_LIMITS["join"].tokens_per_s >= room_polls_per_s


def test_docs_pages_have_a_way_back_to_the_site(client, clock):
    for path in ("/docs", "/redoc"):
        page = client.get(path)
        assert page.status_code == 200 and 'class="nav-brand" href="/tournaments"' in page.text and 'name="viewport"' in page.text, path
        assert "frame-ancestors 'none'" in page.headers["content-security-policy"]


def test_a_round_page_past_the_last_round_is_404(client, clock):
    from web.routes_rounds import is_round_in_tournament

    assert is_round_in_tournament(6, 6) and not is_round_in_tournament(9, 6) and not is_round_in_tournament(0, 6)
    assert is_round_in_tournament(9, 0)  # no tournament yet: no total to check against
    assert client.get("/t/ccworkshop_rome_1234/rounds/2", follow_redirects=False).headers["location"] == "/rounds/2"
