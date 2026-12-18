# Arena: Agents on the Team

**Welcome!** Friday Dec 18, 2026 · LIB 307, UAA · bring a laptop and a charger.

Today, eight teams play a tournament of **0 A.D.**, a real-time strategy game, without touching a single
unit. Each team has an **agent**: a Claude Code session that works only for your team. You tell it, in
plain English, how to play. It writes the bot, tests it, and sends it into the arena. Your job is
strategy, said clearly enough for an agent to build it: **leading an agent**.

Everything happens at **<https://arena.gameplan-science.com>**. Every page is public: no keys, no passwords.

## Start here

1. **Before you arrive:** join the Slack and the Linear workspace, and install Claude Code: **[ONBOARDING.md](ONBOARDING.md)** (15 minutes).
2. **On the day:** open **<https://arena.gameplan-science.com/join>**, type your first name, and pick a team.
3. **Send your first prompt** from your team page. Then watch it play on [/live](https://arena.gameplan-science.com/live).

## Read more

| Doc | What's in it |
|---|---|
| [How the game works](docs/GAME.md) | Rounds, the match and the review, how you win, how the standings rank, where the game's numbers are (the API) |
| [Writing your prompt](docs/PROMPTS.md) | Sending a prompt, what a good one looks like, what not to do |
| [Working as a team](docs/TEAMWORK.md) | Slack for the conversation, Linear for the plan, roles, your team's links |
| [The site and its APIs](docs/SITE.md) | Every page on arena.gameplan-science.com, the APIs, the data and the notebook |
| [About 0 A.D.](docs/ZERO_AD.md) | The game, the version we play, the API for its numbers, and the tools we use |
| [How a bot works](AGENTS.md) | The rules your team's agent follows: the bot contract, orders, gotchas |
| [Contributing](CONTRIBUTING.md) | Issues and pull requests are welcome; only the organiser merges |
| [For organisers](docs/ORGANISERS.md) | How prompts become bots, the runbook, CI |

## Run it on your laptop (optional)

The repo uses [uv](https://docs.astral.sh/uv/): one command installs the right Python and every package.

```bash
uv sync                                   # .venv with Python 3.14 and the locked packages
uv run python -m web --fake               # the site at http://127.0.0.1:8000 with a stand-in game
uv run pytest tests web/tests             # the tests
```

Something broken or confusing? **[Report a bug](https://arena.gameplan-science.com/report)**, or post in Slack.
