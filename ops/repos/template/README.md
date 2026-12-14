# Arena team bot

This is a **private team repo** (Option B). Only this team's bot lives here.
`setup.py --apply` also copies `contract_smoke.py` next to `general.py`.

- Edit `general.py` (`def act(view) -> list`).
- Open a PR. The `check` workflow must pass. One human approval from someone
  other than the author is required. Copilot approvals do not count.
- Merging to the default branch is what the runner hot-reloads (WS7/WS2).

Do not commit tokens. The runner pulls this repo with a read-only credential
Mason stores on the desktop, not in git.

If Mason stays on **Option A** (monorepo, the default), this template is unused
and you edit `factions/<slug>/` in the main Arena repo instead.
