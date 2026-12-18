# Contributing

This repo is public: read it, clone it, run it, and suggest changes. Only the organiser (Mason) merges into `main` and runs the Arena.

## Your bot does not need a pull request

Upload it to the Arena (see [ONBOARDING.md](ONBOARDING.md) and [AGENTS.md](AGENTS.md)). The last upload before a match starts is the one that plays.

## Suggesting a change to the Arena itself

1. Fork the repo and make a branch.
2. Run the checks: `uv sync`, then `uv run bash ops/repos/run-check.sh` and `uv run pytest -q tests web/tests`.
3. Open a pull request against `main` and say what it fixes.

What happens next:

- `main` is protected. Nobody can push to it directly, and a pull request merges only when the `check` CI passes and the organiser merges it.
- CI on a pull request from a fork waits for the organiser's approval before it runs. It runs on GitHub's machines with a read-only token and no secrets.
- Issues and ideas are welcome too, in GitHub issues or in the workshop's Linear and Slack.

## How the Arena is deployed (and why you can't deploy to it)

Nothing in GitHub deploys anything. The Arena runs on the organiser's own machine and reaches `arena.gameplan-science.com` through a Cloudflare tunnel only the organiser controls. A merge to `main` changes nothing live until the organiser pulls it and restarts the stack ([docs/RUNBOOK.md](docs/RUNBOOK.md)). There are no deploy keys, Actions secrets or self-hosted runners.

## Running your own copy

Anyone can run a private Arena from a clone (0 A.D. R28 needed for real matches; `uv sync && uv run python -m web --fake` runs the site with a stand-in engine). Use your own domain or `localhost`; the `arena.gameplan-science.com` name is not yours to point anything at.

Code style: frozen dataclasses and pure functions, full-word names. See [docs/python-style.md](docs/python-style.md).
