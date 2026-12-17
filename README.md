# ultimate_0ad / Arena

Real-time **0 A.D. Release 28** match run by team bots for the *Agents on the Team* workshop (Dec 18, 2026).

## Start here (participants)

- **[ONBOARDING.md](ONBOARDING.md)**: do this before the workshop (clone, Slack, Linear, Herdr, Claude Code).
- **[AGENTS.md](AGENTS.md)** — how to write a legal bot (sandbox, HTTP API, gotchas).
- **`factions/_template/general.py`**: the starter bot. Upload it with your team key (see ONBOARDING.md); a PR is optional.
- **[docs/SPEC.md](docs/SPEC.md)** — contract excerpt (full spec in WS0).
- **CI:** merged PRs must pass the `check` job ([`.github/workflows/check.yml`](.github/workflows/check.yml)). Run it locally: `bash ops/repos/run-check.sh && python -m pytest web/tests -q`.
- **Organisers:** open gaps before the workshop are in [docs/WORKSHOP_READINESS.md](docs/WORKSHOP_READINESS.md).

Cursor teams: `.cursor/rules/arena-team-bot.mdc` and `.cursor/skills/arena-team-bot/SKILL.md`.


## How team bots get to the runner

The **main workshop path** is a keyed zip upload (WS9) into `league/active/<team>/`.

**Optional:** a private `arena-team-<slug>` per team (`ops/repos/setup.py`). Members push to their own repo; `setup.py pull` drops the same files into `league/active/<team>/` so the runner has one source. Attendees have no access to this platform repo. At the retro, `setup.py retro` copies `league/active/<team>/` into `factions/<slug>/`.

Details: **[ops/repos/README.md](ops/repos/README.md)**.
