from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from web.app import create_app
from web.config import Settings
from web.fake import FakeMatch
from web.store import ControlBus, Store


@pytest.fixture(autouse=True)
def _isolate_deaths_file(tmp_path, monkeypatch):
    monkeypatch.setenv("ARENA_DEATHS_FILE", str(tmp_path / "deaths.json"))


@pytest.fixture
def settings(tmp_path) -> Settings:
    s = Settings()
    s.fake_mode = "never"
    s.league_dir = tmp_path / "league"  # never the repo's league/ (tournament.json, uploads)
    s.keys = keys_with_pin(s.keys, TEST_PIN)
    return s


TEST_PIN = "1234"  # team keys in tests are ccworkshop_<slug>_1234 (production PINs are random)


def keys_with_pin(keys, pin):
    from dataclasses import replace

    from web.config import workshop_key

    out = {}
    for key, record in keys.items():
        if record.role == "team":
            record = replace(record, key=workshop_key(record.slug, pin))
        out[record.key] = record
    return out


@pytest.fixture
def full_snap(settings: Settings) -> dict:
    return FakeMatch(settings, ControlBus(), seed=28).snapshot()


@pytest.fixture
def client(settings: Settings, full_snap: dict):
    app = create_app(settings, ingest=False)
    app.state.store.apply_snap(full_snap)
    with TestClient(app) as c:
        yield c


@pytest.fixture
def store(settings: Settings, full_snap: dict) -> Store:
    st = Store(settings)
    st.apply_snap(full_snap)
    return st
