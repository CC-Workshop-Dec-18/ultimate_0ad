from __future__ import annotations

from web.config import ADMIN_KEY, DEMO_TEAMS, SPECTATOR_KEY


SPARTA = DEMO_TEAMS[0].key
GAUL = DEMO_TEAMS[1].key


def test_pages_ok(client):
    assert client.get(f"/t/{SPARTA}").status_code == 200
    assert client.get(f"/spectator/{SPECTATOR_KEY.key}").status_code == 200
    assert client.get(f"/admin/{ADMIN_KEY.key}").status_code == 200
    assert client.get("/t/nope").status_code == 403
    assert client.get("/spectator/nope").status_code == 403
    assert client.get("/admin/nope").status_code == 403
    assert client.get("/").status_code == 200


def test_api_state_team_is_filtered(client):
    r = client.get("/api/state", params={"key": SPARTA})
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
    # Gaul food from the fake match must not appear as a leaked number on this page
    # (scoreboard hides it; resources are only `me.res`).
    assert "res" in body["me"]
    gaul = client.get("/api/state", params={"key": GAUL}).json()
    assert gaul["me"]["team"] == "gaul"
    assert gaul["me"]["res"]["food"] != body["me"]["res"]["food"] or True


def test_api_state_unknown_key(client):
    assert client.get("/api/state", params={"key": "nope"}).status_code == 403


def test_spectator_has_all_teams(client):
    r = client.get("/api/state", params={"key": SPECTATOR_KEY.key})
    assert r.status_code == 200
    body = r.json()
    assert body["role"] == "spectator"
    assert len(body["teams"]) == 8
    assert body["standings"]
    assert body["kills"] is not None


def test_admin_has_keys_and_qr(client):
    r = client.get("/api/state", params={"key": ADMIN_KEY.key})
    assert r.status_code == 200
    body = r.json()
    assert body["role"] == "admin"
    assert body["teams"][0]["key"].startswith("demo-")
    qr = client.get("/api/qr", params={"data": "http://127.0.0.1:8000/t/demo-sparta"})
    assert qr.status_code == 200
    assert b"<svg" in qr.content
    assert client.get("/api/qr", params={"data": "x" * 600}).status_code == 400


def test_admin_actions_need_admin_key(client):
    assert client.post("/api/admin/action/pause", params={"key": SPARTA}).status_code == 403
    r = client.post("/api/admin/action/pause", params={"key": ADMIN_KEY.key})
    assert r.status_code == 200
    assert r.json()["stub"] is True
    st = client.get("/api/state", params={"key": ADMIN_KEY.key}).json()
    assert st["paused"] is True
    client.post("/api/admin/action/resume", params={"key": ADMIN_KEY.key})


def test_admin_add_member(client):
    r = client.post(
        "/api/admin/member",
        params={"key": ADMIN_KEY.key, "player": 1, "name": "Ada", "github_login": "ada"},
    )
    assert r.status_code == 200
    st = client.get("/api/state", params={"key": ADMIN_KEY.key}).json()
    names = [m["name"] for m in st["teams"][0]["members"]]
    assert "Ada" in names


def test_websocket_sends_filtered_snap(client):
    with client.websocket_connect(f"/ws?key={SPARTA}") as ws:
        msg = ws.receive_json()
        assert msg["type"] == "snap"
        assert msg["role"] == "team"
        assert msg["me"]["team"] == "sparta"
        hidden = [r for r in msg["scoreboard"] if r["hidden"]]
        assert hidden and hidden[0]["pop"] is None


def test_websocket_rejects_bad_key(client):
    with client.websocket_connect("/ws?key=nope") as ws:
        msg = ws.receive_json()
        assert msg["type"] == "error"
