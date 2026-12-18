# Where everything is

One table of links for every person and every agent. Your own team's row is in **ME.md** at the
repo root (see [ME.example.md](../ME.example.md)). Site: `https://arena.gameplan-science.com`
(below, paths are on it).

## Each team

| Team | Slug | Team page | Slack channel | Linear project |
|---|---|---|---|---|
| Rome | `rome` | [/team/rome](https://arena.gameplan-science.com/team/rome) | [#team-rome](https://ccworkshopdec18.slack.com/archives/C0CUGQUCDEU) | [Rome](https://linear.app/cc-workshop-dec-18/project/rome-15230f98d108) |
| Athens | `athens` | [/team/athens](https://arena.gameplan-science.com/team/athens) | [#team-athens](https://ccworkshopdec18.slack.com/archives/C0CTS521GN8) | [Athens](https://linear.app/cc-workshop-dec-18/project/athens-60bd91004db1) |
| Sparta | `sparta` | [/team/sparta](https://arena.gameplan-science.com/team/sparta) | [#team-sparta](https://ccworkshopdec18.slack.com/archives/C0CT72LBHEK) | [Sparta](https://linear.app/cc-workshop-dec-18/project/sparta-da31c8aabb22) |
| Gaul | `gaul` | [/team/gaul](https://arena.gameplan-science.com/team/gaul) | [#team-gaul](https://ccworkshopdec18.slack.com/archives/C0CTG7A5S67) | [Gaul](https://linear.app/cc-workshop-dec-18/project/gaul-35f7f4feb5b5) |
| Carthage | `carthage` | [/team/carthage](https://arena.gameplan-science.com/team/carthage) | [#team-carthage](https://ccworkshopdec18.slack.com/archives/C0CTG7A7KMZ) | [Carthage](https://linear.app/cc-workshop-dec-18/project/carthage-ab2b3de00f89) |
| Persia | `persia` | [/team/persia](https://arena.gameplan-science.com/team/persia) | [#team-persia](https://ccworkshopdec18.slack.com/archives/C0CTG7AB67M) | [Persia](https://linear.app/cc-workshop-dec-18/project/persia-cc959f649f65) |
| Maurya | `maurya` | [/team/maurya](https://arena.gameplan-science.com/team/maurya) | [#team-maurya](https://ccworkshopdec18.slack.com/archives/C0CTG7AEPU3) | [Maurya](https://linear.app/cc-workshop-dec-18/project/maurya-e32b64c89782) |
| Britain | `britain` | [/team/britain](https://arena.gameplan-science.com/team/britain) | [#team-britain](https://ccworkshopdec18.slack.com/archives/C0CT72LT823) | [Britain](https://linear.app/cc-workshop-dec-18/project/britain-0acf38e76a99) |

Each Linear project (workspace *CC Workshop Dec 18*) has exactly three parent issues:
`Scout: Know the rivals`, `Analyst: What the numbers say` and `Writer: One prompt per round`.
Find them with the Linear MCP: `list_issues` with `project=<Team>`, the title starting `<Role>:`.
Each round, add a sub-issue under yours: [roles/README.md](roles/README.md) rule 5.

## Shared

| What | Where |
|---|---|
| Setup, step by step (for agents: Markdown) | `/setup` · `/api/setup.md` |
| API docs, every endpoint | `/docs` |
| The tables (list) | `GET /api/data/schema` |
| A table as a file (DuckDB, pandas) | `/api/data/export/<table>.parquet` |
| SQL without installing anything (30 a minute per team) | `POST /api/data/sql` with `{"sql": "SELECT ..."}` |
| Has the data changed? | `GET /api/data/revision` |
| Your team's briefing | `GET /api/history/briefing?team=<slug>` |
| Standings | `GET /api/tournament/standings` |
| A finished round, all teams | `GET /api/tournaments/<id>/rounds/<n>` · page `/rounds/<n>` |
| A round's bots and prompts | `GET /api/rounds/<n>/bots` · `GET /api/rounds/<n>/prompts` |
| A team's prompts, round by round | `GET /api/tournaments/<id>/prompts?team=<slug>` |
| A round's replay | `GET /api/tournaments/<id>/rounds/<n>/replay` |
| Send your team's prompt | your team page, or `POST /api/submit` (team, name, prompt) |
| Your team's fogged view, its rejects | `GET /api/state?team=<slug>` · `GET /api/errors?team=<slug>` |
| Slack and Linear invites | on `/setup` (steps 2 and 3), or ask the organiser |
| GitHub: the workshop and the repo | [CC-Workshop-Dec-18](https://github.com/CC-Workshop-Dec-18) · [ultimate_0ad](https://github.com/CC-Workshop-Dec-18/ultimate_0ad) |
| The roles: Scout, Analyst, Writer | [docs/roles/](roles/README.md) |
| Several agents at once (herdr) | [docs/agent-architecture/](agent-architecture/README.md) |
| How a prompt becomes the bot | [factions/README.md](../factions/README.md) |
