# Arena (`ultimate_0ad`)

Real-time 0 A.D. war fought by bots. See the build spec in the project store.

## Team repos: Option A vs B

**Default is Option A (monorepo).** Mason decides A vs B **before Thursday 17 Dec 2026** (code freeze 8 PM Alaska).

| | Option A (default) | Option B |
|---|---|---|
| Flag | `mode = "monorepo"` in `ops/repos/config.toml` | `mode = "private_team_repos"` |
| Layout | One repo; CODEOWNERS on `factions/<slug>/` | Private `arena-team-<slug>` from a template |
| Rival code | Readable | Not in this repo |

Both are implemented. Do not pick A or B in a drive-by PR — flip the flag, then run `python3 ops/repos/setup.py --apply`. Details, how `check` runs, and what Mason must create in GitHub: **[ops/repos/README.md](ops/repos/README.md)**.
