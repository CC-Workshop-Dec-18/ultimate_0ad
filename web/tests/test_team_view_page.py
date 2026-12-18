"""The team page /tournaments/<id>/team/<slug> (web/static/js/teamview.js): night walk fixes.
B1 the hero lists the members live (the join list), B2 the sidebar is full width under the page on a phone."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="needs node")


def run_node(expression: str):
    script = f"const tv = require({json.dumps(str(ROOT / 'web/static/js/teamview.js'))}); console.log(JSON.stringify({expression}));"
    return json.loads(subprocess.run([NODE, "-e", script], capture_output=True, text=True, check=True).stdout)


@needs_node
def test_the_hero_takes_the_live_members_over_the_summary():
    summary = {"slot": "rome", "members": []}  # the tournament summary, before Ada's join reached it
    live = [{"slug": "rome", "members": ["Ada"]}, {"slug": "athens", "members": ["Bo"]}]
    assert run_node(f"tv.heroMembers({json.dumps(summary)}, {json.dumps(live)}, 'rome')") == ["Ada"]
    assert run_node(f"tv.heroMembers({json.dumps(summary)}, null, 'rome')") == []  # live list failed: the summary's
    assert run_node("tv.heroMembers({members: ['Cy']}, [], 'rome')") == ["Cy"]


def test_the_page_reads_the_live_join_list_and_the_phone_sidebar_is_full_width():
    script = (ROOT / "web/static/js/teamview.js").read_text(encoding="utf-8")
    assert "/teams`).catch(() => null)" in script and "hero(data, live && live.teams)" in script
    css = (ROOT / "web/static/css/teamview.css").read_text(encoding="utf-8")
    assert "flex-direction: column; align-items: stretch;" in css
