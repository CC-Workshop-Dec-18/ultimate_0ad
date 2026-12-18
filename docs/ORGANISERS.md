# For organisers: how prompts become bots

Participants never need this page. It is how the platform turns a team's prompt into the bot that plays.

## How team bots get to the runner

Prompts: `POST /api/submit` (or `/api/prompt`) with `team`, `name`, `prompt` stores them in `league/prompts/`. Each team's engineer writes the bot: by default one fresh headless Claude Agent SDK run per prompt (`tools/team_build.py`; `uv sync` (the `tools` group has claude-agent-sdk), team folders from `python tools/team_agents.py prepare`, the token in `~/.config/arena/team-agent-token`; Sonnet, locked to its folder: it may write only `strategy.py` and run only the offline tester, 150 s timeout, cost per build, logs in `~/.local/share/arena/builds/`), or with `ARENA_AGENT_RUNNER=herdr` one Claude Code session per team (`python tools/team_agents.py up`, herdr tab "teams"). `tools/team_watcher.py --once` (every minute: `arena-team-watcher.timer`, or cron `* * * * * cd <repo> && uv run tools/team_watcher.py --once`) hands each new prompt to its engineer, checks the result in bubblewrap and uploads it with the admin key. Status and cost per team: `GET /api/admin/generations` (admin page).

The **main workshop path** is the team's prompt, turned into a bot and stored by `POST /api/submit` (`team=<slug>`, `name=<who>`; a direct file upload needs the admin key) into `league/active/<team>/`.

**Optional:** a private `arena-team-<slug>` per team (`ops/repos/setup.py`). Members push to their own repo; `setup.py pull` drops the same files into `league/active/<team>/` so the runner has one source. Attendees have no access to this platform repo. At the retro, `setup.py retro` copies `league/active/<team>/` into `factions/<slug>/`.

Details: **[ops/repos/README.md](ops/repos/README.md)**.

## More

- Day-of runbook: [RUNBOOK.md](RUNBOOK.md). Readiness and rehearsal results: [WORKSHOP_READINESS.md](WORKSHOP_READINESS.md).
- Contract: [SPEC.md](SPEC.md). Data: [DATA.md](DATA.md).
- CI: merged PRs must pass the `check` job ([`.github/workflows/check.yml`](../.github/workflows/check.yml)).
  Run it locally: `uv sync --locked && uv run bash ops/repos/run-check.sh && uv run pytest -q -p no:cacheprovider tests web/tests`.
- Only the organiser merges to `main`, and nothing deploys from GitHub: see [CONTRIBUTING.md](../CONTRIBUTING.md).
