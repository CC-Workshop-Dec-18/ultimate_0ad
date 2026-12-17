from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from arena.db import connect, migrate
from arena.history_db import set_revealed
from arena.history_demo import seed_demo_league
from web.app import create_app
from web.config import Settings
from web.history import team_history
from arena.history_db import load_ended_records
from arena.visibility import Viewer


@pytest.fixture()
def hs(tmp_path):
    db = tmp_path / "arena.db"
    conn = connect(db)
    migrate(conn)
    seed_demo_league(conn)
    conn.close()
    s = Settings()
    s.fake_mode = "never"
    s.history_db = str(db)
    return s


@pytest.fixture()
def hc(hs):
    app = create_app(hs, ingest=False)
    with TestClient(app) as c:
        yield c


def key_of(s: Settings, role: str, slug: str = "") -> str:
    return next(k for k, r in s.keys.items() if r.role == role and (role != "team" or r.slug == slug))


def test_pages_need_a_key(hc, hs) -> None:
    """No team secrets: history is public; a team slug where a key went reads as that team."""
    assert hc.get("/history/rome").status_code == 200
    assert hc.get(f"/history/{key_of(hs, 'team', 'rome')}").status_code == 200
    assert hc.get(f"/history/{key_of(hs, 'spectator')}/match/R1A").status_code == 200
    assert hc.get("/api/history/matches?key=nope").status_code == 200
    assert hc.get("/api/history/briefing").status_code == 400  # which team?
    assert hc.get("/api/whoami?key=rome").json()["slug"] == "rome"


def test_team_sees_ended_matches_only(hc, hs) -> None:
    k = key_of(hs, "team", "rome")
    ids = {m["id"] for m in hc.get(f"/api/history/matches?key={k}").json()["matches"]}
    assert ids == {"R1A", "R1B", "R2A", "R2B", "R3A", "R3B"}
    spec = {m["id"] for m in hc.get(f"/api/history/matches?key={key_of(hs, 'spectator')}").json()["matches"]}
    assert "R4A" in spec
    assert hc.get(f"/api/history/match/R4A?key={k}").status_code == 404
    assert hc.get(f"/api/history/match/R4A?key={key_of(hs, 'admin')}").status_code == 200


def test_comparison_shows_all_teams_but_hides_other_hashes(hc, hs) -> None:
    k = key_of(hs, "team", "rome")
    data = hc.get(f"/api/history/match/R2A?key={k}").json()
    rows = {r["slug"]: r for r in data["match"]["results"]}
    assert len(rows) == 8 and rows["sparta"]["kills"] >= 0 and rows["sparta"]["gathered"] > 0
    assert rows["rome"]["bot_sha"] and rows["sparta"]["bot_sha"] is None
    assert data["match"]["series"]["sparta"]
    text = json.dumps(data)
    assert "rush_v3" not in text and "boom economy" not in text
    spec = hc.get(f"/api/history/match/R2A?key={key_of(hs, 'spectator')}").json()
    assert all(r["bot_sha"] for r in spec["match"]["results"])


def test_reveal_opens_hashes(hc, hs) -> None:
    conn = connect(hs.history_db)
    set_revealed(conn)
    conn.close()
    k = key_of(hs, "team", "rome")
    data = hc.get(f"/api/history/match/R2A?key={k}").json()
    assert data["revealed"] and all(r["bot_sha"] for r in data["match"]["results"])


def test_team_page_data(hc, hs) -> None:
    k = key_of(hs, "team", "rome")
    mine = hc.get(f"/api/history/team/rome?key={k}").json()["team"]
    assert [r["round"] for r in mine["rounds"]] == [1, 2, 3]
    assert all(m["bot_sha"] for m in mine["matches"])
    other = hc.get(f"/api/history/team/sparta?key={k}").json()["team"]
    assert len(other["matches"]) == 6 and all(m["bot_sha"] is None for m in other["matches"])
    assert hc.get(f"/api/history/team/ghost?key={k}").status_code == 404


def test_briefing_is_own_team_only(hc, hs) -> None:
    k = key_of(hs, "team", "carthage")
    b = hc.get(f"/api/history/briefing?key={k}&team=sparta").json()
    assert b["team"] == "carthage" and b["round"] == 3
    assert hc.get(f"/api/history/briefing?key={k}&round=2").json()["round"] == 2
    assert hc.get(f"/api/history/briefing?key={k}&round=9").status_code == 404
    spec = key_of(hs, "spectator")
    assert hc.get(f"/api/history/briefing?key={spec}").status_code == 400
    assert hc.get(f"/api/history/briefing?key={spec}&team=sparta").json()["team"] == "sparta"


def test_no_history_db_is_empty_not_error(settings, tmp_path) -> None:
    settings.history_db = str(tmp_path / "empty.db")
    app = create_app(settings, ingest=False)
    with TestClient(app) as c:
        k = key_of(settings, "team", "rome")
        assert c.get(f"/api/history/matches?key={k}").json()["matches"] == []
        assert c.get(f"/api/history/briefing?key={k}").status_code == 404


def test_team_history_pure(hs) -> None:
    conn = connect(hs.history_db)
    records = load_ended_records(conn)
    conn.close()
    th = team_history("gaul", records, Viewer("team", "rome"), False)
    assert th is not None and all(m.bot_sha is None for m in th.matches)
    assert team_history("ghost", records, Viewer("admin"), False) is None


def test_team_page_links_history(hc, hs) -> None:
    k = key_of(hs, "team", "rome")
    html = hc.get(f"/t/{k}").text
    assert "teambrief.js" in html and 'id="brief"' in html


def test_whoami_and_nav_on_every_page(hc, hs) -> None:
    tk, sk, ak = key_of(hs, "team", "rome"), key_of(hs, "spectator"), key_of(hs, "admin")
    assert hc.get(f"/api/whoami?key={tk}").json() == {"role": "team", "slug": "rome", "name": "Rome"}
    assert hc.get(f"/api/whoami?key={sk}").json()["role"] == "spectator"
    assert hc.get("/api/whoami?key=bad").json()["role"] == "spectator"
    pages = [f"/t/{tk}", f"/spectator/{sk}", f"/admin/{ak}", f"/history/{tk}", f"/history/{tk}/season",
             f"/history/{tk}/match/R1A", f"/history/{tk}/team/rome", f"/history/{ak}/season"]
    for url in pages:
        r = hc.get(url)
        assert r.status_code == 200 and "/static/js/nav.js" in r.text and "/static/css/nav.css" in r.text, url
    assert hc.get("/history/bad/season").status_code == 200


def test_season_api(hc, hs) -> None:
    k = key_of(hs, "team", "rome")
    d = hc.get(f"/api/history/season?key={k}").json()
    s = d["season"]
    assert s["matches"] == 6 and s["rounds"] == [1, 2, 3] and len(s["teams"]) == 8
    assert len(s["trend"]) == 24 and d["me"] == "rome"
    top = s["teams"][0]
    assert top["wins"] >= s["teams"][-1]["wins"] and top["match_ids"]
    text = json.dumps(d)
    assert "bot_sha" not in text and "rush_v3" not in text
    assert hc.get("/api/history/season?key=bad").status_code == 200


def test_season_excludes_live_for_everyone_but_counts_ended(hc, hs) -> None:
    spec = hc.get(f"/api/history/season?key={key_of(hs, 'spectator')}").json()["season"]
    assert spec["matches"] == 6  # the running R4A has no results to aggregate


def test_match_highlights_and_chip_stats(hc, hs) -> None:
    k = key_of(hs, "team", "rome")
    d = hc.get(f"/api/history/match/R1A?key={k}").json()
    h = d["highlights"]
    assert h["winner"]["slug"] == d["match"]["winner"] and h["duration_s"] == 600.0
    assert h["top_killer"]["value"] == max(r["kills"] for r in d["match"]["results"])
    cards = hc.get(f"/api/history/matches?key={k}").json()["matches"]
    chip = cards[0]["standings"][0]
    assert {"kills", "losses", "gathered"} <= set(chip)
    assert all(c["status"] == "ended" for c in cards)
