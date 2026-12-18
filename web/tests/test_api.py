from __future__ import annotations

import json

from web.config import MIN_SECRET_CHARS, is_strong_secret
from web.keys import by_role, by_slug


def _key(client, slug: str | None = None, role: str = "team") -> str:
    s = client.app.state.settings
    key_record = by_slug(s, slug) if slug else by_role(s, role)
    assert key_record is not None
    return key_record.key


def test_pages_do_not_flash_connecting(client):
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    js = (root / "static/js/common.js").read_text()
    assert "wsOpened" in js
    assert 'if (haveSnap && wsOpened) setLive("reconnecting")' in js
    assert "haveSnap = true" in js
    assert 'setLive("live")' in js
    for name in ("spectator.html", "team.html", "admin.html", "logs.html"):
        html = (root / "templates" / name).read_text()
        assert "CONNECTING" not in html
        assert "connecting" not in html.lower()
    spec = _key(client, role="spectator")
    page = client.get(f"/spectator/{spec}").text
    assert "CONNECTING" not in page
    assert "connecting" not in page.lower()
    sparta = _key(client, "sparta")
    team = client.get(f"/t/{sparta}").text
    assert "CONNECTING" not in team
    assert "connecting" not in team.lower()


def test_favicon_is_present(client):
    from pathlib import Path

    r = client.get("/favicon.ico")
    assert r.status_code == 200
    assert r.content
    assert "svg" in (r.headers.get("content-type") or "").lower() or r.content[:20].strip().startswith(b"<svg")
    spec = _key(client, role="spectator")
    html = client.get(f"/spectator/{spec}").text
    assert "/favicon.ico" in html
    js = (Path(__file__).resolve().parents[1] / "static/js/minimap.js").read_text()
    assert "buttonZoomPoint" in js
    assert "clampLabel" in js


def test_pages_ok(client):
    sparta = _key(client, "sparta")
    spec = _key(client, role="spectator")
    admin = _key(client, role="admin")
    assert client.get(f"/t/{sparta}").status_code == 200
    assert client.get(f"/spectator/{spec}").status_code == 200
    assert client.get(f"/admin/{admin}").status_code == 200
    assert client.get("/team/sparta").status_code == 200 and client.get("/live").status_code == 200
    assert client.get("/team/atlantis").status_code == 404
    assert client.get("/t/nope").status_code == 404
    assert client.get("/spectator/nope", follow_redirects=False).headers["location"] == "/live"
    assert client.get("/admin/nope").status_code == 403
    assert client.get("/").status_code == 200


def test_an_unknown_key_reads_as_the_public_view(client):
    """No team secrets: a wrong key is not refused on a read, it just sees the public live map."""
    for guess in ("demo-sparta", "demo-admin", "demo-spectator", "admin", "ccworkshop_sparta"):
        assert client.get("/api/state", params={"key": guess}).json()["role"] == "spectator"
        assert client.get(f"/admin/{guess}").status_code == 403
        assert not is_strong_secret(guess)
    assert client.get("/api/state", params={"key": "sparta"}).json()["me"]["team"] == "sparta"


def test_keys_follow_mode(client):
    """Workshop default: team keys are ccworkshop_<slug>_<PIN>; spectator/admin stay random."""
    from web.config import is_workshop_team_key

    for key_record in client.app.state.settings.keys.values():
        if key_record.role == "team":
            assert is_workshop_team_key(key_record.key, key_record.slug)
        else:
            assert len(key_record.key) >= MIN_SECRET_CHARS
            assert is_strong_secret(key_record.key)
            assert not key_record.key.startswith("ccworkshop")
            assert not key_record.key.startswith("demo-")


def test_enter_redirects_to_role_url(client):
    sparta = _key(client, "sparta")
    r = client.get("/enter", params={"key": sparta}, follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/team/sparta"
    spec = _key(client, role="spectator")
    r = client.get("/enter", params={"key": spec}, follow_redirects=False)
    assert r.headers["location"] == "/live"
    assert client.get("/enter", params={"key": "demo-sparta"}, follow_redirects=False).headers["location"] == "/live"
    admin = _key(client, role="admin")
    assert client.get("/enter", params={"key": admin}, follow_redirects=False).headers["location"] == f"/admin/{admin}"


def test_old_links_redirect_and_only_admin_needs_its_key(client):
    sparta = _key(client, "sparta")
    spec = _key(client, role="spectator")
    admin = _key(client, role="admin")
    assert client.get(f"/t/{sparta}", follow_redirects=False).headers["location"] == "/team/sparta"
    assert client.get(f"/spectator/{spec}", follow_redirects=False).headers["location"] == "/live"
    assert client.get(f"/admin/{sparta}").status_code == 403
    assert client.get(f"/t/{spec}").status_code == 404
    assert client.get(f"/t/{admin}").status_code == 404


def test_api_state_team_is_filtered(client):
    sparta = _key(client, "sparta")
    gaul = _key(client, "gaul")
    r = client.get("/api/state", params={"key": sparta})
    assert r.status_code == 200
    body = r.json()
    assert body["me"]["team"] == "sparta"
    assert body["me"]["player"] == 1
    others = [row for row in body["scoreboard"] if row["hidden"]]
    assert others
    for row in others:
        assert row["pop"] is None
        assert row["military"] is None
    assert "visibility" not in body
    gaul_body = client.get("/api/state", params={"key": gaul}).json()
    assert gaul_body["me"]["team"] == "gaul"
    assert gaul_body["me"]["player"] == 2
    assert "kills" in body
    assert isinstance(body["kills"], list)
    assert "events" in body
    assert isinstance(body["events"], list)


def test_team_cannot_fetch_rival_state(client):
    sparta = _key(client, "sparta")
    gaul = _key(client, "gaul")
    body = client.get("/api/state", params={"key": sparta}).json()
    assert body["role"] == "team"
    assert body["me"]["team"] == "sparta"
    dumped = json.dumps(body)
    assert gaul not in dumped
    assert _key(client, role="spectator") not in dumped
    assert _key(client, role="admin") not in dumped
    html = client.get(f"/t/{sparta}").text
    assert gaul not in html
    assert "/t/" + _key(client, "rome") not in html


def test_spectator_state_has_no_team_keys(client):
    spec = _key(client, role="spectator")
    body = json.dumps(client.get("/api/state", params={"key": spec}).json())
    s = client.app.state.settings
    for key_record in s.keys.values():
        if key_record.role != "spectator":
            assert key_record.key not in body


def test_api_state_reads_by_team_slug_or_public(client):
    assert client.get("/api/state", params={"key": "nope"}).json()["role"] == "spectator"
    assert client.get("/api/state").json()["role"] == "spectator"
    body = client.get("/api/state", params={"team": "gaul"}).json()
    assert (body["role"], body["me"]["team"]) == ("team", "gaul")


def test_spectator_has_all_teams(client):
    spec = _key(client, role="spectator")
    r = client.get("/api/state", params={"key": spec})
    assert r.status_code == 200
    body = r.json()
    assert body["role"] == "spectator"
    assert len(body["teams"]) == 8
    assert body["standings"]
    assert body["kills"] is not None
    for t in body["teams"]:
        assert "food" in t["res"]
        assert "infantry" in t["force"]
        assert "civilians" in t["force"]
    assert any(i["label"] == "Food" for i in body["resource_labels"])
    assert any(i["label"] == "Infantry" for i in body["legend"])
    assert body["t"] > 0
    assert body["hq_badges"]
    assert len(body["hq_badges"]) == len(body["teams"])
    assert {b["player"] for b in body["hq_badges"]} == {t["player"] for t in body["teams"]}


def test_team_api_state_omits_rival_hq_badges(client):
    sparta = _key(client, "sparta")
    body = client.get("/api/state", params={"key": sparta}).json()
    me = body["me"]["player"]
    assert body["hq_badges"]
    assert all(b["player"] == me for b in body["hq_badges"])
    spec = client.get("/api/state", params={"key": _key(client, role="spectator")}).json()
    rival_players = [t["player"] for t in spec["teams"] if t["player"] != me]
    assert rival_players
    team_badge_players = {b["player"] for b in body["hq_badges"]}
    assert team_badge_players.isdisjoint(set(rival_players))
    dumped = json.dumps(body["hq_badges"])
    for t in spec["teams"]:
        if t["player"] == me:
            continue
        inf = (t.get("force") or {}).get("infantry")
        civ = (t.get("force") or {}).get("civilians")
        if inf and inf != body["hq_badges"][0].get("infantry"):
            assert str(inf) not in dumped
        if civ and civ != body["hq_badges"][0].get("civilians"):
            assert str(civ) not in dumped


def test_js_clock_uses_game_time():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    common = (root / "static/js/common.js").read_text()
    assert "g.gameTime" in common
    assert "step * 0.2" in common
    spec = (root / "static/js/spectator.js").read_text()
    assert "fmt(gameTime(d))" in spec
    assert "fmt(d.t)" not in spec
    assert "function matchBits(d)" in spec
    assert "matchEnded" in spec
    assert 'bits.push("ended")' not in spec
    assert 'setLive("ended")' in spec
    bits = spec.split("function matchBits(d)", 1)[1].split("startArena", 1)[0]
    assert "running" not in bits
    assert "status" not in bits
    assert "run_id" in bits
    assert "d.match ||" not in bits
    assert 'd.match || "A"' not in spec
    assert '"match "' not in bits
    assert "minted" in bits
    assert "d.match_id" in bits
    team = (root / "static/js/team.js").read_text()
    assert "fmt(gameTime(d))" in team
    admin = (root / "static/js/admin.js").read_text()
    assert "fmt(gameTime(d))" in admin


def test_team_html_has_legend_and_hides_keys(client):
    sparta = _key(client, "sparta")
    html = client.get(f"/t/{sparta}").text
    assert "Your army" in html
    assert 'id="legend"' in html
    assert 'id="force"' in html
    assert "/static/js/iso.js" in html
    assert "/static/js/sprites.js" in html
    assert 'data-zoom="in"' in html
    assert "drag to pan" in html
    assert _key(client, "gaul") not in html
    spec_html = client.get(f"/spectator/{_key(client, role='spectator')}").text
    assert "Standings" in spec_html
    assert "Resources, infantry" in spec_html
    assert "History" in spec_html
    assert "Feed, all teams" not in spec_html
    assert 'id="killfeed"' in spec_html
    assert 'id="killfeed"' in html
    assert "<h2>History</h2>" in html
    assert "Feed, all teams" not in html
    assert 'id="feedtitle"' not in html
    assert "/static/js/iso.js" in spec_html
    assert "/static/js/sprites.js" in spec_html
    assert 'data-zoom="in"' in spec_html
    assert "drag to pan" in spec_html
    assert _key(client, "sparta") not in spec_html


def test_admin_has_keys_and_qr(client):
    admin = _key(client, role="admin")
    sparta = _key(client, "sparta")
    r = client.get("/api/state", params={"key": admin})
    assert r.status_code == 200
    body = r.json()
    assert body["role"] == "admin"
    assert body["teams"][0]["key"] == sparta == "ccworkshop_sparta_1234"
    hdr = {"Authorization": f"Bearer {admin}"}
    qr = client.get("/api/qr", params={"data": f"http://127.0.0.1:8000/t/{sparta}"}, headers=hdr)
    assert qr.status_code == 200
    assert b"<svg" in qr.content
    assert client.get("/api/qr", params={"data": "x" * 600}, headers=hdr).status_code == 400
    # Without the admin key: only a link to this site (an <img> sends no key), as a PNG; anything else 400.
    assert client.get("/api/qr", params={"data": "x"}).status_code == 400
    assert client.get("/api/qr", params={"data": "x"}, headers={"X-Team-Key": sparta}).status_code == 400
    assert client.get("/api/qr", params={"data": "https://evil.example/x"}).status_code == 400
    public = client.get("/api/qr", params={"data": "https://arena.gameplan-science.com/tournaments/T1"})
    assert public.status_code == 200 and public.headers["content-type"] == "image/png" and public.content[:4] == b"\x89PNG"
    assert "immutable" in public.headers["cache-control"]
    assert client.get("/api/qr", params={"data": "http://testserver/tournaments"}).status_code == 200  # the request's own host
    assert client.get("/api/qr", params={"data": "https://arena.gameplan-science.com/#admin_key=k"}).status_code == 400


def test_admin_actions_need_admin_key(client):
    sparta = _key(client, "sparta")
    admin = _key(client, role="admin")
    assert client.post("/api/admin/action/pause", params={"key": sparta}).status_code == 403
    r = client.post("/api/admin/action/pause", params={"key": admin})
    assert r.status_code == 200
    assert r.json()["stub"] is True
    st = client.get("/api/state", params={"key": admin}).json()
    assert st["paused"] is True
    client.post("/api/admin/action/resume", params={"key": admin})


def test_admin_add_member(client):
    admin = _key(client, role="admin")
    r = client.post(
        "/api/admin/member",
        params={"key": admin, "player": 1, "name": "Ada", "github_login": "ada"},
    )
    assert r.status_code == 200
    st = client.get("/api/state", params={"key": admin}).json()
    names = [m["name"] for m in st["teams"][0]["members"]]
    assert "Ada" in names


def test_websocket_sends_filtered_snap(client):
    sparta = _key(client, "sparta")
    with client.websocket_connect(f"/ws?key={sparta}") as ws:
        msg = ws.receive_json()
        assert msg["type"] == "snap"
        assert msg["role"] == "team"
        assert msg["me"]["team"] == "sparta"
        hidden = [r for r in msg["scoreboard"] if r["hidden"]]
        assert hidden and hidden[0]["pop"] is None
        assert _key(client, "gaul") not in json.dumps(msg)


def test_websocket_without_a_key_is_the_public_view(client):
    with client.websocket_connect("/ws?key=nope") as ws:
        assert ws.receive_json()["role"] == "spectator"
    with client.websocket_connect("/ws?team=sparta") as ws:
        assert ws.receive_json()["me"]["team"] == "sparta"


def test_api_rejects_team_sees_own_errors_only(client):
    sparta = _key(client, "sparta")
    gaul = _key(client, "gaul")
    r = client.get("/api/rejects", params={"key": sparta})
    assert r.status_code == 200
    body = r.json()
    assert body["team"] == "sparta"
    assert body["player"] == 1
    errors = [x["error"] for x in body["rejects"]]
    assert any("evaluate" in e for e in errors)
    assert not any("socket" in e for e in errors)
    assert all(x["player"] == 1 for x in body["rejects"])
    gaul_body = client.get("/api/rejects", params={"key": gaul}).json()
    gaul_errors = [x["error"] for x in gaul_body["rejects"]]
    assert any("socket" in e for e in gaul_errors)
    assert not any("evaluate" in e for e in gaul_errors)


def test_api_rejects_by_team_or_everyone(client):
    assert client.get("/api/rejects", params={"team": "sparta"}).json()["team"] == "sparta"
    everyone = client.get("/api/rejects", params={"key": "nope"})
    assert everyone.status_code == 200 and everyone.json()["team"] is None and len({row["team"] for row in everyone.json()["rejects"]}) > 1


def test_api_state_feed_shows_reject_and_not_rival(client):
    sparta = _key(client, "sparta")
    body = client.get("/api/state", params={"key": sparta}).json()
    texts = [e["text"] for e in body["feed"]]
    assert any("order rejected" in t and "evaluate" in t for t in texts)
    assert not any("socket" in t for t in texts)
    assert any(r["source"] == "order" for r in body["rejects"])
    assert all(r["player"] == 1 for r in body["rejects"])
    dumped = json.dumps(body)
    assert "import socket" not in dumped


def test_spectator_state_has_errors_and_events(client):
    spec = _key(client, role="spectator")
    body = client.get("/api/state", params={"key": spec}).json()
    assert "errors" in body
    assert body["errors"] == body["rejects"]
    assert body["errors"]
    assert body["events"]
    kinds = {e["kind"] for e in body["events"]}
    assert "reject" in kinds
    assert "kill" in kinds
    assert body["map"]["name"]
    health = client.get("/api/health").json()
    assert health["map"]
    assert "azure_coast" not in str(health["map"]).lower()
    err = client.get("/api/errors", params={"key": spec}).json()
    assert err["errors"]
    logs = client.get("/api/logs", params={"key": spec}).json()
    assert logs["events"]
    assert logs["errors"]
    assert client.get("/logs").status_code == 200
    html = client.get("/logs").text
    assert "azure_coast" not in html.lower()
    assert "Mainland" in html or "match" in html.lower()


def test_spectator_rejects_sees_all_teams(client):
    spec = _key(client, role="spectator")
    body = client.get("/api/rejects", params={"key": spec}).json()
    sources = {(r["player"], r["source"]) for r in body["rejects"]}
    assert (1, "order") in sources
    assert (2, "bot") in sources
    st = client.get("/api/state", params={"key": spec}).json()
    assert st["rejects"]


def test_team_api_state_and_logs_scope_events(client):
    """Team keys must not receive rival-on-rival chronicle lines."""
    sparta = _key(client, "sparta")
    state = client.get("/api/state", params={"key": sparta}).json()
    logs = client.get("/api/logs", params={"key": sparta}).json()
    for body in (state, logs):
        blob = json.dumps(body.get("events") or []).lower()
        assert "persia wiped" not in blob
        assert "rome razed" not in blob
        assert "athenian" not in blob
    spec = _key(client, role="spectator")
    spec_blob = json.dumps(client.get("/api/state", params={"key": spec}).json().get("events") or []).lower()
    assert "persia wiped" in spec_blob or "rome razed" in spec_blob
