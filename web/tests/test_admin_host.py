"""admin.gameplan-science.com: whoever opens it is the admin, no key (web/admin_host.py). Every other host: unchanged."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from web import admin_host as ah
from web.app import create_app
from web.keys import by_role

ADMIN = {"Host": "admin.gameplan-science.com"}
ARENA = {"Host": "arena.gameplan-science.com"}
PATHS = ("/api/admin/whoami", "/api/admin/tournament/maker", "/api/admin/teams", "/api/admin/generations")


def test_admin_hosts_come_from_the_env_and_compare_without_the_port():
    assert ah.admin_hosts({}) == frozenset({"admin.gameplan-science.com"})
    assert ah.admin_hosts({"ARENA_ADMIN_HOSTS": " Admin.Example.com, b.example "}) == frozenset({"admin.example.com", "b.example"})
    assert ah.admin_hosts({"ARENA_ADMIN_HOSTS": ""}) == frozenset()
    hosts = ah.admin_hosts({})
    assert ah.is_admin_host("ADMIN.gameplan-science.com:443", hosts) and not ah.is_admin_host("arena.gameplan-science.com", hosts)
    assert not ah.is_admin_host("admin.gameplan-science.com.evil.example", hosts) and not ah.is_admin_host("", hosts)
    assert ah.has_own_key([(b"authorization", b"Bearer x")]) and not ah.has_own_key([(b"authorization", b" ")])


@pytest.fixture
def client(settings, monkeypatch):
    monkeypatch.delenv("ARENA_ADMIN_HOSTS", raising=False)
    with TestClient(create_app(settings, ingest=False)) as test_client:
        yield test_client


def test_the_admin_host_is_the_admin_without_a_key_and_the_arena_host_never_is(client):
    for path in PATHS:
        assert client.get(path, headers=ADMIN).status_code == 200, path
        assert client.get(path, headers=ARENA).status_code == 403, path
        assert client.get(path).status_code == 403, path  # 127.0.0.1 / testserver: no admin without the key
    # the response cache never hands the admin host's answer to the public host
    assert client.get("/api/admin/tournament/maker", headers=ADMIN).status_code == 200
    assert client.get("/api/admin/tournament/maker", headers=ARENA).status_code == 403


def test_the_key_still_works_everywhere(client, settings):
    key = {"Authorization": "Bearer " + by_role(settings, "admin").key}
    for host in (ADMIN, ARENA, {}):
        assert client.get("/api/admin/whoami", headers={**host, **key}).status_code == 200
    assert client.get("/api/admin/whoami", headers={**ADMIN, "Authorization": "Bearer nope"}).status_code == 403  # its own key wins
