"""Each team's engineer: its folder, and (herdr runner only) one Sonnet Claude Code session per team.

    python tools/team_agents.py prepare              # build the team folders: all the SDK runner needs
    python tools/team_agents.py up                   # herdr runner: folders, the "teams" tab, 8 sessions rome..britain
    python tools/team_agents.py up --teams rome,gaul
    python tools/team_agents.py status
    python tools/team_agents.py down                 # stops only the sessions and the tab it started

Each team works in ~/.cache/arena-teams/<slug>/ (ARENA_TEAMS_DIR), which holds a CLAUDE.md, the
arena-bot-writer skill, read-only copies of the SDK and the docs, the offline tester with recorded
game states, and strategy.py, the only file it may write. Its .claude/settings.json allows Read in its
folder, Write/Edit on strategy.py and one Bash command, `python3 tester.py`; nothing else (no web, no
other shell, no agents), and the Bash sandbox has no network. Each session runs with a private HOME
(~/.cache/arena-teams/.home/<slug>), so it never sees Mason's ~/.claude config or memory, and with no
DISPLAY / WAYLAND_DISPLAY, so nothing it starts can open a window.

Sign-in: the sessions need a Claude token in their own environment. Put a long-lived one from
`claude setup-token` in ARENA_TEAM_AGENT_TOKEN or ~/.config/arena/team-agent-token (mode 600). For a
short test, --token-from-login reuses this machine's current login token (it expires in hours).
tools/team_watcher.py feeds them the teams' prompts; the admin key never goes in these folders.

With the SDK runner (ARENA_AGENT_RUNNER=sdk, the default) there are no sessions to start or stop:
the watcher makes one headless Agent SDK run per prompt in the prepared folder (tools/team_build.py),
with the same settings, tools, private HOME and token. `up` / `down` / `status` are for herdr mode.
"""

from __future__ import annotations

import argparse
import inspect
import json
import os
import pwd
import shutil
import stat
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
KIT = ROOT / "tools" / "bot_writer"
TEAM_ORDER = ("rome", "athens", "sparta", "gaul", "carthage", "persia", "maurya", "britain")
NATIONS = {"rome": "Rome", "athens": "Athens", "sparta": "Sparta", "gaul": "Gaul", "carthage": "Carthage",
           "persia": "Persia", "maurya": "Maurya", "britain": "Britain"}
TEAMS_DIR = Path(os.environ.get("ARENA_TEAMS_DIR") or Path.home() / ".cache" / "arena-teams")
# The account's own home, not $HOME: the watcher runs with the site's HOME (e.g. ~/.cache/arena-live/home).
TOKEN_FILE = Path(os.environ.get("ARENA_TEAM_AGENT_TOKEN_FILE") or Path(pwd.getpwuid(os.getuid()).pw_dir) / ".config" / "arena" / "team-agent-token")
TAB_LABEL = "teams"
TESTER_COMMAND = "python3 tester.py"
# The tester in this folder, the harmless ways agents write it; a pipe into tail/head or a 2>&1 is read-only
# and allowed as it is. Anything else in Bash (a heredoc that writes files, another script) stays denied.
TESTER_COMMANDS = tuple(f"{python} tester.py{argument}" for python in ("python3", "python")
                        for argument in ("", " strategy.py", " ./strategy.py"))
TESTER_HINT = ("Run the tester with exactly `python3 tester.py` (a `2>&1 | tail -20` after it is fine). It is the only "
               "Bash command allowed: write strategy.py with the Write/Edit tools, never from Bash (a heredoc or "
               "`python3 -` that writes files is denied; that denial does not mean the tester is denied).")
ALLOWED_TOOLS = ("Read", "Glob", "Grep", "Edit", "Write", "Bash", "Skill")
# Team folders made before general.py became strategy.py: prepare() renames these.
LEGACY_NAMES = {"general.py": "strategy.py", "previous_general.py": "previous_strategy.py"}
REFERENCE_FILES = {  # repo file -> name under reference/
    "AGENTS.md": "AGENTS.md",
    "docs/python-style.md": "python-style.md",
    "factions/_template/strategy.py": "template_strategy.py",
    "docs/examples/simple_bot.py": "simple_bot.py",
}

CLAUDE_MD = """# {nation}'s agent

You are {nation}'s agent for this tournament (team `{slug}`). Each message is your team's prompt
for round N: turn it into `strategy.py` faithfully, test it with the tester, then reply
`DONE <sha8>` or `FAILED <reason>`.

- Load the `arena-bot-writer` skill first (it is in .claude/skills/) and follow it every round.
- Fidelity first: `.claude/skills/arena-bot-writer/FIDELITY.md`. Implement exactly what the team
  asked, as well as you can, and nothing more: no strategy of your own, no fixing their plan, no
  extra help, even one you think is weak. Say at the top of strategy.py how you read their prompt.
- You may only read files in this folder, write `strategy.py`, and run `{tester}`.
- The runner calls `act(view)` every 2 game-seconds, with 150 ms to answer.
- Game data: `arena/game_stats.json` (costs, health, attack, speed per civ and kind) and `arena/catalog.json`
  (which building trains what, per phase). Read them through `arena.cost(kind, civ)`, `arena.can_afford(view, kind)`
  and `arena.soldier_kind(civ)` (also `arena.WORKER_KIND`, `arena.UNIT_WORDS`); never redeclare costs or kinds:

  ```python
  capital = view.capital()
  if arena.can_afford(view, "barracks"):
      orders.append(arena.orders.build(builder_ids, "barracks", capital.x + 30, capital.z))
  soldier_kind = arena.soldier_kind(view.me.civ)
  if arena.can_afford(view, soldier_kind, 5):
      orders.append(arena.orders.train(capital.id, soldier_kind, 5))
  ```
- The previous round's bot is `previous_strategy.py`; last round's public reveal is in `round/`; the map facts (every start) and last round's stuck warnings are in `map_facts.txt`.
"""


# ---- pure: what goes in a team folder -----------------------------------------------------


@dataclass(frozen=True)
class TeamFolder:
    slug: str
    path: Path
    home: Path


def team_folder(slug: str, root: Path = TEAMS_DIR) -> TeamFolder:
    return TeamFolder(slug, root / slug, root / ".home" / slug)


def claude_md(slug: str) -> str:
    return CLAUDE_MD.format(nation=NATIONS.get(slug, slug.title()), slug=slug, tester=TESTER_COMMAND)


def settings_json() -> dict[str, Any]:
    """Project settings: read here, write strategy.py, run the tester; the Bash sandbox has no network."""
    return {
        "permissions": {
            "defaultMode": "dontAsk",
            "allow": [
                "Read(./**)", "Glob(./**)", "Grep(./**)",
                "Edit(./strategy.py)", "Write(./strategy.py)",
                *(f"Bash({command})" for command in TESTER_COMMANDS),
                "Skill(arena-bot-writer)",
            ],
            "deny": [
                "WebFetch", "WebSearch", "Agent", "Task", "NotebookEdit",
                "Edit(./.claude/**)", "Edit(./CLAUDE.md)", "Edit(./tester.py)", "Edit(./states/**)", "Edit(./arena/**)",
            ],
        },
        "sandbox": {"enabled": True, "autoAllowBashIfSandboxed": False, "allowUnsandboxedCommands": False, "network": {"allowedDomains": []}},
        "enableAllProjectMcpServers": False,
        "includeCoAuthoredBy": False,
    }


def claude_json(folder: Path, version: str) -> dict[str, Any]:
    """The private HOME's ~/.claude.json: onboarding done and this folder trusted, so no dialog blocks startup."""
    return {
        "hasCompletedOnboarding": True,
        "lastOnboardingVersion": version,
        "theme": "dark",
        "projects": {str(folder): {"hasTrustDialogAccepted": True, "allowedTools": [], "hasClaudeMdExternalIncludesApproved": False}},
    }


def claude_args(model: str = "sonnet") -> list[str]:
    """Arguments for `claude` (after herdr's `--`)."""
    return [
        "--model", model,
        "--permission-mode", "dontAsk",
        "--setting-sources", "project",
        "--strict-mcp-config",
        "--tools", ",".join(ALLOWED_TOOLS),
        "--disallowedTools", "WebFetch", "WebSearch", "Agent", "Task",
    ]


def session_env(folder: TeamFolder, token: str, path: str) -> dict[str, str]:
    """Environment of a team's pane: private HOME, the token, no display, nothing of this session."""
    return {
        "HOME": str(folder.home),
        "XDG_CONFIG_HOME": str(folder.home / ".config"),
        "XDG_DATA_HOME": str(folder.home / ".local" / "share"),
        "XDG_CACHE_HOME": str(folder.home / ".cache"),
        "XDG_STATE_HOME": str(folder.home / ".local" / "state"),
        "CLAUDE_CODE_OAUTH_TOKEN": token,
        "PATH": path,
        "DISPLAY": "",
        "WAYLAND_DISPLAY": "",
        "SDL_VIDEODRIVER": "dummy",
        "DISABLE_AUTOUPDATER": "1",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
    }


def api_reference() -> str:
    """reference/api.md from the SDK itself, so it never drifts: every order helper and View method."""
    sys.path.insert(0, str(ROOT))
    import arena
    from arena import View

    lines = ["# Arena SDK reference (generated from arena/)", "", "## Orders: `arena.orders.<name>(...)`", ""]
    for name, function in inspect.getmembers(arena.orders, inspect.isfunction):
        if name.startswith("_") or function.__module__ != "arena.orders" or name in ("entity_id",):
            continue
        doc = (inspect.getdoc(function) or "").split("\n\n")[0].replace("\n", " ")
        lines.append(f"- `{name}{inspect.signature(function)}`: {doc}")
    lines += ["", "## View: what `act(view)` gets", ""]
    for name, member in inspect.getmembers(View):
        if name.startswith("_") or name in ("from_state",) or not (callable(member) or isinstance(member, property)):
            continue
        doc = (inspect.getdoc(member) or "").split("\n\n")[0].replace("\n", " ")
        signature = str(inspect.signature(member)) if callable(member) else ""
        lines.append(f"- `view.{name}{signature}`: {doc}")
    from arena.view import PlayerInfo

    lines += ["", "## Other players: `view.players[id]` (an `arena.PlayerInfo`)", "",
              "- " + ", ".join(f"`.{f}`" for f in PlayerInfo.__dataclass_fields__) + ", `.mutual_ally`, `.is_in`",
              "- " + " ".join((inspect.getdoc(PlayerInfo) or "").split("\n\n")[-1].split())]
    from arena import costs

    lines += ["", "## Game data: `arena.<name>` (never redeclare these in strategy.py)", ""]
    for name in ("cost", "can_afford", "soldier_kind", "house_room", "building_costs"):
        function = getattr(costs, name)
        doc = (inspect.getdoc(function) or "").split("\n\n")[0].replace("\n", " ")
        lines.append(f"- `arena.{name}{inspect.signature(function)}`: {doc}")
    lines += [f"- `arena.WORKER_KIND` = `{costs.WORKER_KIND!r}`, `arena.BUILDING_KINDS` = `{costs.BUILDING_KINDS!r}`",
              "- `arena.UNIT_WORDS`: words in a kind or class that mean a unit, not a building."]
    catalog = json.loads((ROOT / "arena" / "catalog.json").read_text())
    lines += ["", "## Kinds (arena/catalog.json)", "",
              "- units: " + ", ".join(f"`{k}`" for k in catalog.get("units") or {}),
              "- structures: " + ", ".join(f"`{k}`" for k in catalog.get("structures") or {}),
              "- classes for `view.units(cls)`: " + ", ".join(f"`{k}`" for k in catalog.get("classes") or ()),
              "- not trainable by some civs at all: see `untrainable` in catalog.json (the tester checks)."]
    return "\n".join(lines) + "\n"


# ---- impure: folders ----------------------------------------------------------------------


def make_writable(path: Path) -> None:
    for item in [path, *path.rglob("*")] if path.is_dir() else [path]:
        if item.exists() and not item.is_symlink():
            item.chmod(item.stat().st_mode | stat.S_IWUSR)


def read_only(path: Path) -> None:
    for item in [*path.rglob("*")] if path.is_dir() else [path]:
        if item.is_file():
            item.chmod(item.stat().st_mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))


def copy_tree(source: Path, target: Path) -> None:
    if target.exists():
        make_writable(target)
        shutil.rmtree(target)
    shutil.copytree(source, target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))


def claude_version() -> str:
    try:
        return subprocess.run(["claude", "--version"], capture_output=True, text=True, timeout=30).stdout.split()[0]
    except (OSError, IndexError, subprocess.TimeoutExpired):
        return "0"


def prepare(folder: TeamFolder, version: str) -> None:
    """(Re)build a team folder. Keeps its strategy.py, previous_strategy.py, prompt.md and round/.

    A folder from before the rename keeps its bot: general.py becomes strategy.py, previous_general.py
    becomes previous_strategy.py, and the old reference copy of the template goes."""
    folder.path.mkdir(parents=True, exist_ok=True)
    make_writable(folder.path)
    for old, new in LEGACY_NAMES.items():
        if (folder.path / old).is_file() and not (folder.path / new).exists():
            (folder.path / old).rename(folder.path / new)
    (folder.path / "reference" / "template_general.py").unlink(missing_ok=True)
    copy_tree(ROOT / "arena", folder.path / "arena")
    copy_tree(KIT / "states", folder.path / "states")
    copy_tree(KIT / "skill", folder.path / ".claude" / "skills" / "arena-bot-writer")
    (folder.path / "reference").mkdir(exist_ok=True)
    for source, name in REFERENCE_FILES.items():
        shutil.copyfile(ROOT / source, folder.path / "reference" / name)
    (folder.path / "reference" / "api.md").write_text(api_reference())
    shutil.copyfile(KIT / "tester.py", folder.path / "tester.py")
    shutil.copyfile(ROOT / "web" / "submissions.py", folder.path / "upload_check.py")
    (folder.path / "CLAUDE.md").write_text(claude_md(folder.slug))
    (folder.path / ".claude" / "settings.json").write_text(json.dumps(settings_json(), indent=2) + "\n")
    (folder.path / "round").mkdir(exist_ok=True)
    if not (folder.path / "strategy.py").exists():
        shutil.copyfile(ROOT / "factions" / "_template" / "strategy.py", folder.path / "strategy.py")
    if not (folder.path / "previous_strategy.py").exists():
        shutil.copyfile(ROOT / "factions" / "_template" / "strategy.py", folder.path / "previous_strategy.py")
    (folder.path / "prompt.md").touch()
    for name in ("arena", "states", ".claude", "reference", "tester.py", "upload_check.py", "CLAUDE.md"):
        read_only(folder.path / name)
    (folder.path / "strategy.py").chmod(0o644)
    folder.home.mkdir(parents=True, exist_ok=True)
    (folder.home / ".claude").mkdir(exist_ok=True)
    (folder.home / ".claude.json").write_text(json.dumps(claude_json(folder.path, version), indent=2) + "\n")


# ---- impure: herdr --------------------------------------------------------------------------


def herdr(*args: str, timeout_s: float = 120) -> dict[str, Any]:
    done = subprocess.run(["herdr", *args], capture_output=True, text=True, timeout=timeout_s)
    if done.returncode != 0:
        raise RuntimeError(f"herdr {' '.join(args[:3])}: {(done.stderr or done.stdout).strip()[:400]}")
    try:
        return json.loads(done.stdout or "{}")
    except ValueError:
        return {"raw": done.stdout}


def env_flags(env: dict[str, str]) -> list[str]:
    return [flag for key, value in env.items() for flag in ("--env", f"{key}={value}")]


def read_token(from_login: bool) -> str:
    token = os.environ.get("ARENA_TEAM_AGENT_TOKEN", "").strip()
    if not token and TOKEN_FILE.exists():
        token = TOKEN_FILE.read_text().strip()
    if not token and from_login:
        credentials = json.loads((Path.home() / ".claude" / ".credentials.json").read_text())
        token = credentials["claudeAiOauth"]["accessToken"]
    if not token:
        raise SystemExit("no token: set ARENA_TEAM_AGENT_TOKEN or ~/.config/arena/team-agent-token (claude setup-token), or pass --token-from-login")
    return token


def state_path(root: Path) -> Path:
    return root / "agents.json"


def load_state(root: Path) -> dict[str, Any]:
    path = state_path(root)
    return json.loads(path.read_text()) if path.exists() else {}


def save_state(root: Path, state: dict[str, Any]) -> None:
    root.mkdir(parents=True, exist_ok=True)
    state_path(root).write_text(json.dumps(state, indent=2) + "\n")


def grid_splits(count: int) -> list[tuple[int, str]]:
    """How to cut one pane into `count` (up to 8): (index of the pane to split, direction), in order.
    Two rows of up to four: split right to make the columns of the top row, then each column down."""
    columns = min(4, max(1, (count + 1) // 2))
    plan: list[tuple[int, str]] = []
    for column in range(1, columns):
        plan.append((column - 1, "right"))
    for column in range(count - columns):
        plan.append((column, "down"))
    return plan


def up(args: argparse.Namespace) -> int:
    root = Path(args.root)
    teams = [t for t in args.teams.split(",") if t] if args.teams else list(TEAM_ORDER)
    state = load_state(root)
    if state.get("tab_id"):
        print(f"already up (tab {state['tab_id']}); run down first", file=sys.stderr)
        return 1
    token = read_token(args.token_from_login)
    version = claude_version()
    path = os.pathsep.join(dict.fromkeys([str(Path(shutil.which("claude") or "claude").parent), "/usr/local/bin", "/usr/bin", "/bin"]))
    folders = [team_folder(slug, root) for slug in teams]
    for folder in folders:
        prepare(folder, version)
    workspace = args.workspace or os.environ.get("HERDR_WORKSPACE_ID") or ""
    first = folders[0]
    created = herdr("tab", "create", *(["--workspace", workspace] if workspace else []), "--cwd", str(first.path),
                    "--label", TAB_LABEL, "--no-focus", *env_flags(session_env(first, token, path)))
    result = created.get("result") or created
    tab_id = result["tab"]["tab_id"] if isinstance(result.get("tab"), dict) else result["tab"]
    panes = [result["root_pane"]["pane_id"] if isinstance(result.get("root_pane"), dict) else result["root_pane"]]
    state = {"tab_id": tab_id, "workspace": workspace, "panes": {}, "agents": []}
    save_state(root, state)
    for index, (split_index, direction) in enumerate(grid_splits(len(folders))):
        folder = folders[len(panes)]
        split = herdr("pane", "split", panes[split_index], "--direction", direction, "--cwd", str(folder.path), "--no-focus",
                      *env_flags(session_env(folder, token, path)))
        pane = (split.get("result") or split)["pane"]
        panes.append(pane["pane_id"] if isinstance(pane, dict) else pane)
    for folder, pane in zip(folders, panes):
        state["panes"][folder.slug] = pane
        save_state(root, state)
        herdr("agent", "start", folder.slug, "--kind", "claude", "--pane", pane, "--timeout", "90000", "--", *claude_args(args.model), timeout_s=120)
        state["agents"].append(folder.slug)
        save_state(root, state)
        print(f"{folder.slug}: started in pane {pane} ({folder.path})", flush=True)
    return 0


def down(args: argparse.Namespace) -> int:
    root = Path(args.root)
    state = load_state(root)
    if not state.get("tab_id"):
        print("nothing to stop")
        return 0
    for slug in state.get("agents") or []:
        pane = (state.get("panes") or {}).get(slug)
        try:
            agent = herdr("agent", "get", slug)
            if pane and pane not in json.dumps(agent):
                print(f"{slug}: the agent with that name is not in our pane {pane}; leaving it alone")
                continue
            herdr("agent", "send-keys", slug, "ctrl+c")
            herdr("agent", "send-keys", slug, "ctrl+c")
        except RuntimeError as exc:
            print(f"{slug}: {exc}")
    try:
        herdr("tab", "close", state["tab_id"])
        print(f"closed tab {state['tab_id']}")
    except RuntimeError as exc:
        print(f"tab {state['tab_id']}: {exc}")
    state_path(root).unlink(missing_ok=True)
    return 0


def status(args: argparse.Namespace) -> int:
    state = load_state(Path(args.root))
    print(json.dumps(state, indent=2) if state else "down")
    for slug in state.get("agents") or []:
        try:
            agent = herdr("agent", "get", slug)
            print(slug, json.dumps((agent.get("result") or agent).get("agent", agent))[:200])
        except RuntimeError as exc:
            print(slug, exc)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=("prepare", "up", "down", "status"))
    parser.add_argument("--teams", help="comma list of team slugs (default: all eight)")
    parser.add_argument("--root", default=str(TEAMS_DIR))
    parser.add_argument("--workspace", help="herdr workspace for the tab (default: this pane's)")
    parser.add_argument("--model", default="sonnet")
    parser.add_argument("--token-from-login", action="store_true", help="reuse this machine's current Claude login token (short test only)")
    args = parser.parse_args(argv)
    if args.command == "prepare":
        version = claude_version()
        for slug in args.teams.split(",") if args.teams else TEAM_ORDER:
            prepare(team_folder(slug, Path(args.root)), version)
            print(f"prepared {team_folder(slug, Path(args.root)).path}")
        return 0
    return {"up": up, "down": down, "status": status}[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
