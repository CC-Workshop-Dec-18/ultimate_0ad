#!/usr/bin/env python3
"""Unit tests for per-team private repos. GitHub and git are mocked. No network."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

OPS = Path(__file__).resolve().parent
sys.path.insert(0, str(OPS))

import league  # noqa: E402
import setup as repo_setup  # noqa: E402

ROSTER_TEXT = """
owner: mjveilleux
template_repo: arena-team-template
repo_prefix: arena-team-
meta_slug: mason
teams:
  rome:
    - alice
    - bob
  athen:
    - cara
  brit: []
  gaul: []
  pers: []
  cart: []
  maur: []
  mason:
    - mjveilleux
"""


def roster() -> league.Roster:
    return league.load_roster_yaml(ROSTER_TEXT)


class RosterTests(unittest.TestCase):
    def test_real_roster_file(self) -> None:
        loaded = league.load_roster_file(OPS / "roster.yaml")
        self.assertEqual(loaded.owner, "mjveilleux")
        self.assertEqual(loaded.meta_slug, "mason")
        self.assertEqual(len(loaded.teams), 8)
        self.assertEqual(len(loaded.attendee_teams()), 7)
        self.assertTrue(loaded.team("mason").is_meta)
        self.assertEqual(loaded.repo_name("rome"), "arena-team-rome")
        self.assertEqual(loaded.team("mason").members, ("mjveilleux",))

    def test_filled_roster_parses_members(self) -> None:
        loaded = roster()
        self.assertEqual(loaded.team("rome").members, ("alice", "bob"))
        self.assertEqual(loaded.team("athen").members, ("cara",))
        self.assertFalse(loaded.team("rome").is_meta)

    def test_rejects_wrong_team_count(self) -> None:
        with self.assertRaises(ValueError):
            league.load_roster_yaml(ROSTER_TEXT.replace("  brit: []\n", ""))

    def test_rejects_duplicate_login_across_teams(self) -> None:
        bad = ROSTER_TEXT.replace("  athen:\n    - cara\n", "  athen:\n    - alice\n")
        with self.assertRaises(ValueError):
            league.load_roster_yaml(bad)

    def test_comments_and_quotes(self) -> None:
        text = """
        owner: "mjveilleux"
        template_repo: arena-team-template
        repo_prefix: arena-team-
        meta_slug: mason
        teams:
          rome:
            - 'alice' # comment
          athen: []
          brit: []
          gaul: []
          pers: []
          cart: []
          maur: []
          mason:
            - mjveilleux
        """.replace("        ", "")
        loaded = league.load_roster_yaml(text)
        self.assertEqual(loaded.team("rome").members, ("alice",))


class PlanCreateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.roster = roster()
        self.files = ("README.md", "strategy.py", "strategy.md")

    def test_empty_github_creates_template_and_eight_repos_and_invites(self) -> None:
        actions = league.plan_create(self.roster, league.ExistingState.empty(), self.files)
        kinds = [a.kind for a in actions]
        self.assertIn("create_template", kinds)
        self.assertEqual(kinds.count("generate_repo"), 8)
        invites = [a for a in actions if a.kind == "invite"]
        self.assertEqual(
            {(a.repo, a.username) for a in invites},
            {
                ("arena-team-rome", "alice"),
                ("arena-team-rome", "bob"),
                ("arena-team-athen", "cara"),
            },
        )
        self.assertFalse(any(a.username == "mjveilleux" for a in invites))
        self.assertTrue(all(a.repo != "arena-team-gaul" or a.kind != "invite" for a in actions))

    def test_idempotent_when_repos_and_collaborators_exist(self) -> None:
        existing = league.ExistingState(
            repos=frozenset(
                ["arena-team-template"]
                + [self.roster.repo_name(t.slug) for t in self.roster.teams]
            ),
            collaborators={
                "arena-team-rome": frozenset({"alice", "bob"}),
                "arena-team-athen": frozenset({"cara"}),
            },
        )
        actions = league.plan_create(self.roster, existing, self.files)
        kinds = [a.kind for a in actions]
        self.assertNotIn("create_template", kinds)
        self.assertIn("patch_template", kinds)
        self.assertNotIn("generate_repo", kinds)
        self.assertEqual([a for a in actions if a.kind == "invite"], [])

    def test_invite_only_missing_member(self) -> None:
        existing = league.ExistingState(
            repos=frozenset(
                ["arena-team-template"]
                + [self.roster.repo_name(t.slug) for t in self.roster.teams]
            ),
            collaborators={"arena-team-rome": frozenset({"alice"})},
        )
        actions = league.plan_create(self.roster, existing, self.files)
        invites = [(a.repo, a.username) for a in actions if a.kind == "invite"]
        self.assertIn(("arena-team-rome", "bob"), invites)
        self.assertNotIn(("arena-team-rome", "alice"), invites)

    def test_members_only_invited_to_own_repo(self) -> None:
        actions = league.plan_create(self.roster, league.ExistingState.empty(), self.files)
        for action in actions:
            if action.kind == "invite" and action.username == "cara":
                self.assertEqual(action.repo, "arena-team-athen")

    def test_template_relpaths_skip_bytecode(self) -> None:
        paths = repo_setup.template_relpaths(OPS / "template")
        self.assertEqual(paths, ("README.md", "strategy.md", "strategy.py"))

    def test_handout_mentions_github_dev(self) -> None:
        text = "\n".join(league.handout_lines(self.roster))
        self.assertIn("https://github.dev/mjveilleux/arena-team-rome", text)
        self.assertIn("press .", text)


class SnapshotRetroTests(unittest.TestCase):
    def test_snapshots_roundtrip(self) -> None:
        pins = (
            league.TeamPin("rome", "mjveilleux/arena-team-rome", "abc123"),
            league.TeamPin("mason", "mjveilleux/arena-team-mason", "def456"),
        )
        payload = league.snapshots_payload(pins, "2026-12-14T18:00:00+00:00")
        self.assertEqual(league.pins_from_snapshots(payload), pins)

    def test_retro_copies_into_factions(self) -> None:
        pins = (league.TeamPin("rome", "mjveilleux/arena-team-rome", "abc123"),)
        copies = league.retro_copies(pins, Path("league/active"), Path("factions"))
        self.assertEqual(copies[0].source, "league/active/rome")
        self.assertEqual(copies[0].destination, "factions/rome")
        self.assertEqual(copies[0].sha, "abc123")


class FakeGitHub:
    def __init__(self) -> None:
        self.repos: set[str] = set()
        self.files: dict[tuple[str, str], bytes] = {}
        self.collaborators: dict[str, set[str]] = {}
        self.invites: list[tuple[str, str, str]] = []
        self.patches: list[tuple[str, dict]] = []
        self.generated: list[str] = []

    def existing_state(self, roster: league.Roster) -> league.ExistingState:
        collabs = {
            name: frozenset(logins) for name, logins in self.collaborators.items()
        }
        return league.ExistingState(repos=frozenset(self.repos), collaborators=collabs)

    def create_template(self, name: str) -> None:
        self.repos.add(name)

    def patch_repo(self, name: str, body: dict) -> None:
        self.patches.append((name, body))
        self.repos.add(name)

    def put_file(self, repo: str, destination: str, content: bytes, message: str) -> None:
        self.files[(repo, destination)] = content

    def generate_from_template(self, template: str, name: str) -> None:
        assert template in self.repos
        self.repos.add(name)
        self.generated.append(name)

    def invite(self, repo: str, username: str, permission: str) -> None:
        self.invites.append((repo, username, permission))
        self.collaborators.setdefault(repo, set()).add(username.lower())


class SetupCreateTests(unittest.TestCase):
    def test_apply_creates_and_invites_then_second_run_is_noop_invites(self) -> None:
        gh = FakeGitHub()
        loaded = roster()
        template_dir = OPS / "template"
        repo_setup.perform_create(loaded, gh, template_dir, dry_run=False)
        self.assertIn("arena-team-template", gh.repos)
        self.assertEqual(len(gh.generated), 8)
        self.assertEqual(
            set(gh.invites),
            {
                ("arena-team-rome", "alice", "push"),
                ("arena-team-rome", "bob", "push"),
                ("arena-team-athen", "cara", "push"),
            },
        )
        before = list(gh.invites)
        repo_setup.perform_create(loaded, gh, template_dir, dry_run=False)
        self.assertEqual(gh.invites, before)

    def test_dry_run_does_not_touch_github(self) -> None:
        gh = FakeGitHub()
        repo_setup.perform_create(roster(), gh, OPS / "template", dry_run=True)
        self.assertEqual(gh.repos, set())
        self.assertEqual(gh.invites, [])

    def test_no_ruleset_actions(self) -> None:
        gh = FakeGitHub()
        actions = league.plan_create(
            roster(), league.ExistingState.empty(), ("README.md",)
        )
        self.assertFalse(any("ruleset" in a.kind for a in actions))
        repo_setup.perform_create(roster(), gh, OPS / "template", dry_run=False)
        self.assertFalse(any("ruleset" in json.dumps(p) for p in gh.patches))


class PullRetroIoTests(unittest.TestCase):
    def test_pull_records_sha_and_retro_copies_tree(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            active_dir = root / "league" / "active"
            snap_path = root / "league" / "snapshots.json"
            factions = root / "factions"
            git = MagicMock()

            def fake_sync(url: str, destination: Path, ref: str, sha: str | None) -> str:
                destination.mkdir(parents=True)
                (destination / "strategy.py").write_text("def act(view):\n    return []\n")
                (destination / ".git").mkdir()
                (destination / ".git" / "HEAD").write_text("abc")
                return "abc123deadbeef"

            git.sync = fake_sync
            pins = repo_setup.perform_pull(
                roster(),
                git,
                active_dir,
                snap_path,
                ref="main",
            )
            self.assertEqual(pins[0].sha, "abc123deadbeef")
            self.assertTrue((active_dir / "rome" / "strategy.py").is_file())
            self.assertFalse((active_dir / "rome" / ".git").exists())
            payload = json.loads(snap_path.read_text())
            self.assertEqual(payload["teams"]["rome"]["sha"], "abc123deadbeef")

            copies = repo_setup.perform_retro(pins, active_dir, factions)
            rome = factions / "rome" / "strategy.py"
            self.assertTrue(rome.is_file())
            self.assertFalse((factions / "rome" / ".git").exists())
            self.assertEqual(copies[0].destination, str(factions / "rome"))

            # Idempotent retro: run twice, still one strategy.py and no .git.
            repo_setup.perform_retro(pins, active_dir, factions)
            self.assertTrue(rome.is_file())
            self.assertFalse((factions / "rome" / ".git").exists())


if __name__ == "__main__":
    unittest.main()
