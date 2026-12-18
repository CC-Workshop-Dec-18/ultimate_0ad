# WS8: optional private repo per team

The **main workshop path** is a keyed zip upload into `league/active/<team>/` (WS9). This script is **optional** for teams that want a private GitHub repo instead of (or in addition to) zip upload.

`setup.py pull` writes into that same `league/active/<team>/` tree so the runner has one source. Shared-repo / fork+PR is rejected.

Layout (personal account `mjveilleux`, no org):

| Repo | Who |
|---|---|
| `ultimate_0ad` (this repo) | Platform only. Attendees have **no** access. |
| `arena-team-template` | Starter `strategy.py` / `strategy.md` / README. |
| `arena-team-<slug>` × 8 | 7 attendee teams + `mason` (meta). Members get **push** on their repo only and commit to `main`. |

No rulesets, no required reviews, no auto-merge, no GitHub Actions on team repos.

Lean CLI: **create** (includes invite), **pull**, **retro**.

## What Mason runs (only if using private repos)

1. Fill [`roster.yaml`](roster.yaml): GitHub usernames under each slug. One team per login. Empty list = create the repo with no invites yet.
2. Admin token: classic PAT (`repo`) or fine-grained **Administration: write** + **Repository creation: write** on **All repositories**.
3. Dry-run, then apply (this PR never creates real repos):

```bash
python3 ops/repos/setup.py create           # dry-run (default)
python3 ops/repos/setup.py create --apply   # GITHUB_TOKEN / GH_TOKEN in the env
```

`--apply` creates the template, generates `arena-team-<slug>`, sets private / no forks / no issues / no wiki, and invites each member as **push** on their repo only. Idempotent. Tokens never go on argv or in git.

4. Send the printed handout (repo URL + `github.dev` link). Members **must accept the invite** before the day.
5. Read-only token for pull (below). After the workshop, `pull` then `retro`, then revoke both tokens.

## Tokens

Never commit tokens. Store them in the desktop env / secret store.

| Token | Who | Scopes |
|---|---|---|
| Admin (create/invite) | Mason | Fine-grained **Administration: write** + **Repository creation: write** on All repositories, or classic **`repo`**. Expiry: day after the workshop. |
| Read (`pull`) | Runner host | Fine-grained **Contents: read** on the eight `arena-team-*` repos (and the template). Expiry: day after. Revoke after retro. |

## What attendees do (private-repo option)

1. Accept the GitHub invite.
2. Open the team repo. Press **`.`** (or the `github.dev` link) — no clone, no install.
3. Edit `strategy.py` / `strategy.md`. Commit to `main`.
4. Or skip this and use the keyed zip upload (main path).

## Pull and retro

```bash
python3 ops/repos/setup.py pull    # league/active/<team>/ + league/snapshots.json
python3 ops/repos/setup.py retro   # copy league/active/<team>/ into factions/<slug>/
```

`pull` clones each `main`, records the SHA, and leaves a `.git`-free tree so it matches an unzipped upload. `league/` is gitignored. `retro` reveals into this repo.

Entry file is `strategy.py`. `contract_smoke.py` accepts `strategy.py` or an old `general.py`.

## How `check` runs (this repo only)

Workflow: [`.github/workflows/check.yml`](../../.github/workflows/check.yml). Job name **`check`**.

On GitHub-hosted `ubuntu-latest`, **without 0 A.D.**:

1. Checkout, Python 3.12.
2. If `pyproject.toml` exists (WS0), `pip install -e .`.
3. [`run-check.sh`](run-check.sh): harness self-test, league unit tests (GitHub mocked), smoke the template bot. Then `make test` / `tests/test_contract.py` when those exist (WS0 / WS3 — not in this PR).

No secrets in workflows. Team repos have no Actions.

## Script

```bash
python3 ops/repos/setup.py                  # dry-run create
python3 ops/repos/setup.py create --apply   # GitHub API; GITHUB_TOKEN in the env
python3 ops/repos/setup.py pull
python3 ops/repos/setup.py retro
```

Pure plan/roster logic: [`league.py`](league.py). Tests: [`test_league.py`](test_league.py) (no network).
