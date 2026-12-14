# WS8: repos, `check`, and rules

Mason decides **Option A vs B before Thursday 17 Dec 2026** (code freeze 8 PM Alaska). This PR implements **both**, behind a flag. **Default is A.**

Flag: `mode` in [`config.toml`](config.toml).

| Mode | Value | What it is |
|---|---|---|
| **A (default)** | `monorepo` | One repo. [`CODEOWNERS`](../../.github/CODEOWNERS) gives each team `factions/<slug>/`. Rival bots are readable. |
| **B** | `private_team_repos` | Private `arena-team-<slug>` from [`template/`](template/). Runner pulls each with a **read-only** token stored on the desktop, never in git. |

Do not flip the flag in a drive-by PR. Mason changes `config.toml` and runs `setup.py --apply`.

## How `check` runs

Workflow: [`.github/workflows/check.yml`](../../.github/workflows/check.yml). Job name **`check`** (this is the required status context).

On GitHub-hosted `ubuntu-latest`, **without 0 A.D.**, under 60 s for the test step:

1. Checkout, Python 3.12.
2. If `pyproject.toml` exists (WS0), `pip install -e .` (the SDK).
3. [`run-check.sh`](run-check.sh):
   - Always: [`contract_smoke.py --self-test`](contract_smoke.py) — accepts `testdata/good`, rejects `testdata/bad` (`evaluate` is illegal).
   - If `Makefile` exists: `make test` (WS0).
   - Else if `tests/test_contract.py` exists: `pytest tests/test_contract.py` (WS3; 200 snapshots, budget, ownership — not in this PR).
   - Else: smoke `factions/*/general.py` if present.

Option B team repos use [`template/.github/workflows/check.yml`](template/.github/workflows/check.yml): same job name, `python3 contract_smoke.py --bot .`.

No secrets in workflows. Optional 60 s desktop battle against `starter_economy` is documented in [`desktop-battle.yml.example`](desktop-battle.yml.example) and is **not** a required check.

## Script

```bash
python3 ops/repos/setup.py                  # dry-run (default)
python3 ops/repos/setup.py --write-codeowners
python3 ops/repos/setup.py --print-ruleset
python3 ops/repos/setup.py --apply          # GitHub API; needs GITHUB_TOKEN in the env
```

`--apply` reads `GITHUB_TOKEN` or `GH_TOKEN` from the environment. It never takes a token on argv and never writes one to disk.

- **A:** writes CODEOWNERS, upserts the ruleset on `ultimate_0ad`.
- **B:** also creates private `arena-team-template`, pushes `template/`, generates `arena-team-<slug>` from it, applies the ruleset on each (or once at org level).

Payload: [`ruleset.json`](ruleset.json).

- 1 approving review.
- `require_last_push_approval`: someone **other than the author / last pusher**.
- Required status: **`check`** (GitHub Actions app id 15368).
- `bypass_actors`: **[]**.
- No `copilot_code_review` rule (automatic Copilot review is off).
- Blocks force-push and branch deletion.

## What Mason must create in GitHub (manual)

The script cannot finish org policy, Copilot approvals, or tokens. Do this in the UI:

### 1. Organization (recommended)

This repo is under the **user** `mjveilleux`. GitHub Teams, org rulesets, and org Copilot policy need an **organization**.

1. Create an org (name up to you, e.g. `uaa-arena`).
2. Transfer or fork `ultimate_0ad` into it, or set `github.org` in `config.toml` and keep the repo where it is if you add the org as owner later.
3. Create one org **team** per faction: `arena-rome`, `arena-athen`, … (see [`teams.toml`](teams.toml)). Add the human members.
4. Give each team **write** on the paths they own (A: the monorepo; B: only their private repo).

A personal account can still use Option A with `@user` CODEOWNERS entries (`github_logins` in `teams.toml`) and a **repository** ruleset. It cannot have `@org/team` owners.

### 2. Ruleset

Either run `python3 ops/repos/setup.py --apply` with an admin token, **or** paste `ruleset.json`:

- Org: **Settings → Repository → Rulesets → New branch ruleset**, target `ultimate_0ad` (A) or also `arena-team-*` (B).
- Repo: **Settings → Rules → Rulesets** on `ultimate_0ad`.

Confirm:

- Enforcement: Active, default branch.
- Require a pull request: **1** approval, dismiss stale reviews, require CODEOWNERS, **require approval of the most recent push** (someone other than the author).
- Require status checks to pass: **`check`**.
- Bypass list: **empty**.
- Do **not** enable “Automatically request Copilot code review”.

### 3. Copilot approvals off

Rulesets cannot turn off Copilot *approvals*. Click this:

- **Org (preferred):** Settings → Copilot → Code review → Approvals → **Count Copilot approvals toward merge requirements: Disabled everywhere**. Also disable “Allow Copilot to approve pull requests” if present.
- **Repo:** Settings → Copilot → Code review / Auto-approval → turn off **Allow Copilot to approve pull requests** and **Allow Copilot approvals to count toward merge requirements**.

### 4. Actions

Enable GitHub Actions on the arena repo (and on team repos if B). First `check` run must complete once so the required status context exists; the API payload already names it.

### 5. Option B only (if chosen Thursday)

- Fine-grained (or classic) **read-only** token for the runner to clone `arena-team-*`. Put it in the desktop `.env` / systemd credential — **not** in this repo.
- Optional Actions secret `ARENA_SDK_TOKEN` on the template if team CI must `pip install` the private SDK. Not needed for the template smoke, which is self-contained.
- Do not create those secrets in this PR.

### 6. Do not commit secrets

No PATs, team keys, or webhook secrets in git. Workshop tokens live on the desktop.
