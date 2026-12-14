"""``/evaluate`` is runner-only. Never expose it to bots or HTTP."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from arena.constants import EVALUATE_RUNNER_ONLY
from web.app import create_app


def test_constant_frozen() -> None:
    assert EVALUATE_RUNNER_ONLY is True


def test_web_has_no_evaluate_route() -> None:
    app = create_app(enable_pubsub=False)
    paths = []
    for route in app.routes:
        path = getattr(route, "path", "") or ""
        paths.append(path)
        assert "evaluate" not in path.lower()
    client = TestClient(app)
    assert client.get("/evaluate").status_code == 404
    assert client.post("/evaluate", json={"js": "1"}).status_code == 404


def test_sdk_does_not_export_evaluate() -> None:
    import arena

    assert not hasattr(arena, "evaluate")
    assert not hasattr(arena.orders, "evaluate")
    init = Path("arena/__init__.py").read_text()
    assert "def evaluate" not in init
    assert "/evaluate" in init  # documented as forbidden
