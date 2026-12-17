# ultimate_0ad / Arena

Real-time **0 A.D. Release 28** match run by team bots for the *Agents on the Team* workshop (Dec 18, 2026).

## Start here (participants)

1. **[ONBOARDING.md](ONBOARDING.md)**: do this before the workshop (clone, Slack, Linear, Herdr, Claude Code).
2. **Pick a team:** <https://arena.gameplan-science.com/join>.
3. **Write a bot:** read [AGENTS.md](AGENTS.md), then start from [`factions/_template/general.py`](factions/_template/general.py) then send your team's prompt from your team page `/team/<slug>` (details coming). No keys or PINs.
4. **Watch:** [standings](https://arena.gameplan-science.com/standings) and [live](https://arena.gameplan-science.com/live). API docs are at [/docs](https://arena.gameplan-science.com/docs).

## For organisers

- Day-of runbook: [docs/RUNBOOK.md](docs/RUNBOOK.md). Readiness and rehearsal results: [docs/WORKSHOP_READINESS.md](docs/WORKSHOP_READINESS.md).
- Contract: [docs/SPEC.md](docs/SPEC.md). Data: [docs/DATA.md](docs/DATA.md).
- **CI:** merged PRs must pass the `check` job ([`.github/workflows/check.yml`](.github/workflows/check.yml)). Run it locally: `bash ops/repos/run-check.sh && python -m pytest web/tests -q`.

Cursor teams: `.cursor/rules/arena-team-bot.mdc` and `.cursor/skills/arena-team-bot/SKILL.md`.


## How team bots get to the runner

The **main workshop path** is the team's prompt, turned into a bot and stored by `POST /api/submit` (`team=<slug>`, `name=<who>`; a direct file upload needs the admin key) into `league/active/<team>/`.

**Optional:** a private `arena-team-<slug>` per team (`ops/repos/setup.py`). Members push to their own repo; `setup.py pull` drops the same files into `league/active/<team>/` so the runner has one source. Attendees have no access to this platform repo. At the retro, `setup.py retro` copies `league/active/<team>/` into `factions/<slug>/`.

Details: **[ops/repos/README.md](ops/repos/README.md)**.
