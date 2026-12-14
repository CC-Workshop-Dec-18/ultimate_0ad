# WS8: private repo per team

Mason approved **one private GitHub repo per team**. Attendees see only their own bot. The shared-repo / fork+PR model is rejected: a collaborator on one repo can read every folder, PR, and fork.

Layout (personal account `mjveilleux`, no org):

| Repo | Who |
|---|---|
| `ultimate_0ad` (this repo) | Platform only. Attendees have **no** access. |
| `arena-team-template` | Starter `strategy.py` / `strategy.md` / README. |
| `arena-team-<slug>` × 8 | 7 attendee teams + `mason` (meta). Members get **push** on their repo only and commit to `main`. |

No rulesets, no required reviews, no auto-merge, no GitHub Actions on team repos. A bad commit cannot reach a match: the runner pins a SHA at pull/lock and keeps the previous good tree on failure.

## What Mason runs before the workshop

1. Fill [`roster.yaml`](roster.yaml): GitHub usernames under each slug. One team per login. Leave a list empty to create the repo with no invites yet.
2. Create a **classic PAT (`repo`)** or a **fine-grained PAT** with Administration: write and Repository creation: write on **All repositories** (select-repo tokens cannot create new repos).
3. Dry-run, then apply (does **not** run until you pass `--apply`; this PR never creates real repos):

```bash
python3 ops/repos/setup.py create           # dry-run (default)
python3 ops/repos/setup.py create --apply   # needs GITHUB_TOKEN / GH_TOKEN in the env
```

`--apply` creates the template, generates `arena-team-<slug>` from it, sets private / no forks / no issues / no wiki, and invites each member as **push** on their repo only. Idempotent. Tokens never go on argv or in git.

4. Send the printed handout (repo URL + `github.dev` link). Members **must accept the invite** before the day.
5. Create a **second**, read-only token for the runner (and the meta agent). See below.
6. After the workshop, `pull` then `retro`, then **revoke** both tokens.

## Tokens

Never commit tokens. Store them in the desktop env / secret store.

| Token | Who | Scopes |
|---|---|---|
| Admin (create/invite) | Mason, day before | Fine-grained: **Administration: write** + **Repository creation: write** on All repositories, or classic **`repo`**. Expiry: day after the workshop. |
| Read (runner + meta) | Runner host; also given to the meta agent | Fine-grained PAT, **Contents: read** only, scoped to `arena-team-template` and the eight `arena-team-*` repos. Expiry: day after. Revoke after retro. |

The read token can technically `git clone` every team repo. Treat it as a secret. The meta agent's "ended rounds only" rule is policy, not enforced by GitHub.

Classic `repo` on the runner would also work but is broader than needed.

## What attendees do

1. Accept the GitHub invite (email or github.com/notifications).
2. Open the team repo. Press **`.`** (or use the `github.dev` link) — no clone, no install.
3. Edit `strategy.py` and `strategy.md`. Commit to `main`.
4. Watch the team page for pass/fail from the runner (when WS2/WS5 land). There is no PR step.

## Pull and retro

Read token in the env:

```bash
python3 ops/repos/setup.py pull    # league/teams/<slug>/ + league/snapshots.json (SHA per team)
python3 ops/repos/setup.py retro   # copy those trees into factions/<slug>/ (no .git)
```

`pull` is what the runner and the meta agent use. `league/` is gitignored. `retro` is the reveal into this repo.

Entry file is `strategy.py`. The runner today looks for `general.py` (PR #3/#4); either the loader accepts `strategy.py` or the snapshot step copies it. `contract_smoke.py` already accepts either name.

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
python3 ops/repos/setup.py --write-codeowners
```

Pure plan/roster logic: [`league.py`](league.py). Tests: [`test_league.py`](test_league.py) (no network).
