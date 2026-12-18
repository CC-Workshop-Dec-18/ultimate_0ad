"""The shared response cache (web/response_cache.py), the live view's per-snapshot bodies (web/store.py) and
the /ws pump: a burst of identical reads costs one build; nothing per-team or admin is shared or made public."""

from __future__ import annotations

import asyncio
import gzip
import json

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.testclient import TestClient

from web import response_cache as rc
from web.app import create_app, tournament_token
from web.config import KeyRecord, Settings
from web.store import Store, view_body_of, view_cache_key

# ---- pure rules -----------------------------------------------------------------------


def test_live_fogged_and_admin_paths_are_never_cached():
    rules = rc.compiled_rules(rc.DEFAULT_RULES)
    for path in ("/api/state", "/api/logs", "/api/errors", "/api/rejects", "/ws", "/api/admin/round",
                 "/admin/x/rounds", "/api/join", "/api/whoami", "/api/report/1/screenshot"):
        assert rc.rule_for(path, rules) is None, path
    for path in ("/api/rounds", "/api/rounds/3", "/api/rounds/3/bots", "/api/rounds/3/prompts", "/api/public/rounds/3",
                 "/api/public/tournament", "/api/tournament/standings", "/api/history/match/R3-M1",
                 "/api/tournaments", "/api/tournaments/T1/rounds/2/bots/rome"):
        assert rc.rule_for(path, rules) is not None, path


def test_credentials_and_team_make_an_answer_private():
    assert rc.is_shared_view([], b"")
    assert not rc.is_shared_view([], b"team=rome")
    assert not rc.is_shared_view([(b"x-team-key", b"k")], b"")
    assert not rc.is_shared_view([], b"key=abc")
    assert rc.credentials_of([(b"authorization", b"Bearer s")], b"key=k&x=1") == ("authorization=Bearer s", "?key=k")
    assert rc.cache_control_for(True, 30.0) == b"public, max-age=5"  # never longer than CLIENT_MAX_AGE_S
    assert rc.cache_control_for(False, 2.0) == b"private, max-age=2"


def test_cache_keys_hash_credentials_and_carry_the_tournament_state():
    first = rc.cache_key("GET", "/api/rounds", b"", ("x-team-key=secret",), ("T1", "review", 3, 3))
    assert "secret" not in first
    assert first != rc.cache_key("GET", "/api/rounds", b"", ("x-team-key=other",), ("T1", "review", 3, 3))
    assert first != rc.cache_key("GET", "/api/rounds", b"", ("x-team-key=secret",), ("T1", "match", 4, 3))


def test_etag_matching_and_static_cache_control():
    assert rc.matches_etag(b'W/"a", "b"', b'"b"') and rc.matches_etag(b"*", b'"x"')
    assert not rc.matches_etag(b"", b'"x"') and not rc.matches_etag(b'"a"', b'"b"')
    assert rc.static_cache_control("/static/css/arena.css", b"v=3") == rc.VERSIONED_STATIC_CACHE
    assert rc.static_cache_control("/static/css/arena.css", b"") == rc.UNVERSIONED_STATIC_CACHE
    assert rc.static_cache_control("/api/rounds", b"v=3") is None


def test_tournament_token_changes_when_a_round_is_revealed():
    from web.tournament_flow import Tournament

    running = Tournament(id="T1", stage="match", round=2, revealed_through=1)
    review = Tournament(id="T1", stage="review", round=2, revealed_through=2)
    assert tournament_token(running) != tournament_token(review)
    assert tournament_token(review)[1] == "review"  # ResponseCache reads the stage second
    assert tournament_token(None) == ()


# ---- the middleware -------------------------------------------------------------------


def counting_app(state: dict) -> FastAPI:
    app = FastAPI()
    builds: dict[str, int] = {}

    def count(name: str) -> int:
        builds[name] = builds.get(name, 0) + 1
        return builds[name]

    @app.get("/api/rounds/{round_no}")
    async def round_view(round_no: int, request: Request):
        await asyncio.sleep(0.05)  # a slow build: concurrent requests must wait for it, not repeat it
        n = count(f"round{round_no}")
        if state.get("refuse"):
            return JSONResponse({"error": "not yet"}, status_code=409)
        return {"round": round_no, "build": n, "who": request.headers.get("x-team-key", ""), "pad": "x" * 3000}

    @app.get("/api/tournament")
    async def immutable():
        count("tournament")
        return JSONResponse({"ok": True}, headers={"cache-control": "public, max-age=31536000, immutable"})

    @app.get("/api/state")
    async def live():
        return {"build": count("state")}

    @app.get("/bot/AGENTS.md")
    async def text():
        return PlainTextResponse("y" * 2000)

    app.state.builds = builds
    return app


@pytest.fixture()
def cached():
    state = {"token": ("T1", "review", 3, 3)}
    inner = counting_app(state)
    app = rc.ResponseCache(inner, state_token=lambda: state["token"])
    return app, inner.state.builds, state


def test_a_burst_builds_once(cached):
    app, builds, _ = cached

    async def burst():
        import httpx

        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
            return await asyncio.gather(*(client.get("/api/rounds/3") for _ in range(50)))

    replies = asyncio.run(burst())
    assert all(reply.status_code == 200 for reply in replies)
    assert builds["round3"] == 1
    assert len({reply.json()["build"] for reply in replies}) == 1


def test_a_state_change_or_other_credentials_build_again(cached):
    app, builds, state = cached
    with TestClient(app) as client:
        client.get("/api/rounds/3")
        client.get("/api/rounds/3")
        assert builds["round3"] == 1
        keyed = client.get("/api/rounds/3", headers={"X-Team-Key": "rome-key"})
        assert keyed.json()["who"] == "rome-key" and builds["round3"] == 2
        assert keyed.headers["cache-control"].startswith("private")
        assert client.get("/api/rounds/3").json()["who"] == ""  # the keyed answer is never served to someone else
        state["token"] = ("T1", "match", 4, 3)
        client.get("/api/rounds/3")
        assert builds["round3"] == 3


def test_errors_are_not_kept(cached):
    app, builds, state = cached
    state["refuse"] = True
    with TestClient(app) as client:
        assert client.get("/api/rounds/5").status_code == 409
        assert client.get("/api/rounds/5").status_code == 409
        assert builds["round5"] == 2
        state["refuse"] = False
        assert client.get("/api/rounds/5").status_code == 200


def test_gzip_etag_304_and_head(cached):
    app, builds, _ = cached
    with TestClient(app) as client:
        client.head("/api/rounds/7")  # a HEAD never fills the cache with an empty body
        zipped = client.get("/api/rounds/7", headers={"accept-encoding": "gzip"})
        assert zipped.headers["content-encoding"] == "gzip" and zipped.json()["round"] == 7
        plain = client.get("/api/rounds/7", headers={"accept-encoding": "identity"})
        assert "content-encoding" not in plain.headers and plain.json() == zipped.json()
        assert plain.headers["cache-control"] == "public, max-age=2"
        again = client.get("/api/rounds/7", headers={"if-none-match": plain.headers["etag"]})
        assert again.status_code == 304 and again.content == b""
        assert builds["round7"] == 1


def test_a_routes_own_cache_control_is_kept(cached):
    app, _, _ = cached
    with TestClient(app) as client:
        client.get("/api/tournament")
        assert client.get("/api/tournament").headers["cache-control"] == "public, max-age=31536000, immutable"


def test_uncached_paths_pass_through(cached):
    app, builds, _ = cached
    with TestClient(app) as client:
        client.get("/api/state")
        client.get("/api/state")
        assert builds["state"] == 2


def test_entries_are_bounded():
    state = {"token": ()}
    app = rc.ResponseCache(counting_app(state), state_token=lambda: (), max_entries=3)
    with TestClient(app) as client:
        for round_no in range(10):
            client.get(f"/api/rounds/{round_no}")
    assert len(app.entries) == 3 and app.total_bytes == sum(entry.size_bytes for entry in app.entries.values())


# ---- the live view: one body per snapshot and viewer -------------------------------------


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("ARENA_DEATHS_FILE", str(tmp_path / "deaths.json"))
    settings = Settings()
    settings.fake_mode = "never"
    from web.fake import FakeMatch

    live = Store(settings)
    live.apply_snap(FakeMatch(settings, live.control).snapshot())
    return live


def team(slug: str, player: int) -> KeyRecord:
    return KeyRecord(key="", role="team", slug=slug, name=slug.title(), color="#888888", player=player)


def test_view_body_is_built_once_per_snapshot_and_viewer(store):
    sparta = team("sparta", 1)
    first = store.view_body(sparta)
    assert store.view_body(sparta) is first
    assert json.loads(first.text) == store.view_for(sparta)
    assert json.loads(gzip.decompress(first.gzip_body)) == store.view_for(sparta)
    gaul = store.view_body(team("gaul", 2))
    assert gaul.body != first.body and json.loads(gaul.text)["me"]["team"] == "gaul"  # fog: never another team's
    store.apply_snap(dict(store.full, t=float(store.full["t"]) + 5))
    assert store.view_body(sparta) is not first and store.view_body(sparta).version > first.version


def test_admin_view_is_never_kept(store):
    admin = KeyRecord(key="a", role="admin", slug="admin", name="Admin", color="#888888")
    assert store.view_body(admin) is not store.view_body(admin)
    assert view_cache_key(admin) not in store._views


def test_view_body_matches_the_old_wire_format():
    body = view_body_of({"b": "é", "a": [1, 2]}, 7)
    assert body.text == '{"b":"é","a":[1,2]}' and body.version == 7 and body.etag.startswith('"')


class SlowSocket:
    """A browser on bad wifi: each send takes a while."""

    def __init__(self, delay_s: float) -> None:
        self.delay_s = delay_s
        self.sent: list[str] = []

    async def send_text(self, text: str) -> None:
        await asyncio.sleep(self.delay_s)
        self.sent.append(text)


def test_a_slow_socket_never_holds_up_the_broadcast(store):
    store.ws_min_gap_s = 0.0

    async def scenario():
        slow, fast = SlowSocket(0.3), SlowSocket(0.0)
        await store.register(slow, team("sparta", 1))
        await store.register(fast, team("gaul", 2))
        for step in range(5):
            store.apply_snap(dict(store.full, t=float(store.full["t"]) + 1 + step))
            started = asyncio.get_running_loop().time()
            await store.broadcast()
            assert asyncio.get_running_loop().time() - started < 0.05
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.9)  # the slow send in flight, then the newest one
        store.drop(slow)
        store.drop(fast)
        return slow, fast

    slow, fast = asyncio.run(scenario())
    assert len(fast.sent) >= 5  # one per snapshot
    assert 2 <= len(slow.sent) < len(fast.sent)  # the slow one skipped to the newest
    last = json.loads(slow.sent[-1])
    assert last["t"] == store.full["t"] and last["me"]["team"] == "sparta"


# ---- the app ---------------------------------------------------------------------------


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("ARENA_DEATHS_FILE", str(tmp_path / "deaths.json"))
    settings = Settings()
    settings.fake_mode = "never"
    settings.league_dir = tmp_path / "league"
    settings.history_db = str(tmp_path / "arena.db")
    app = create_app(settings, ingest=False)
    from web.fake import FakeMatch

    app.state.store.apply_snap(FakeMatch(settings, app.state.store.control).snapshot())
    with TestClient(app) as test_client:
        yield test_client


def test_api_state_is_fogged_compressed_and_never_stored(client):
    sparta = client.get("/api/state?team=sparta", headers={"accept-encoding": "gzip"})
    gaul = client.get("/api/state?team=gaul", headers={"accept-encoding": "gzip"})
    assert sparta.headers["cache-control"] == "no-store" and sparta.headers["content-encoding"] == "gzip"
    assert sparta.json()["me"]["team"] == "sparta" and gaul.json()["me"]["team"] == "gaul"
    assert client.get("/api/state?team=sparta", headers={"if-none-match": sparta.headers["etag"]}).status_code == 304
    assert client.get("/api/state").json()["role"] == "spectator"


def test_public_reads_say_how_long_they_keep(client):
    reply = client.get("/api/rounds")
    assert reply.status_code == 200 and reply.headers["cache-control"].startswith("public, max-age=")
    assert client.get("/api/rounds", headers={"if-none-match": reply.headers["etag"]}).status_code == 304
    assert client.get("/static/css/arena.css?v=1").headers["cache-control"] == "public, max-age=31536000, immutable"


def test_html_pages_revalidate_and_static_files_keep_their_long_cache(client):
    """A deploy must show at once: pages say no-cache (Mason's browser kept the old /join), assets keep ?v= caching."""
    from web.response_cache import with_html_cache_control
    for path in ("/", "/join", "/tournaments", "/live"):
        reply = client.get(path)
        assert reply.status_code == 200 and reply.headers["cache-control"] == "no-cache", path
    assert "no-cache" not in client.get("/static/js/nav.js?v=1").headers.get("cache-control", "")
    own = [(b"content-type", b"text/html"), (b"cache-control", b"no-store")]
    assert with_html_cache_control(own) == own
    assert with_html_cache_control([(b"content-type", b"application/json")]) == [(b"content-type", b"application/json")]
