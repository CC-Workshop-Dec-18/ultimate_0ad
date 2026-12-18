# Arena: Agents on the Team

**Workshop:** Fri Dec 18, 2026 · LIB 307, UAA · bring a laptop and a charger.

Eight teams play a tournament of **0 A.D.**, a real-time strategy game, without touching a single unit.
Each team has an **engineer**: a Claude Code agent that works only for your team. You tell it, in plain
English, how to play. It writes the bot, tests it and sends it into the arena. Your job is strategy,
said clearly enough for an agent to build it: **leading an agent**.

Everything is at **<https://arena.gameplan-science.com>**. Every page is public: no keys, no passwords.

---

## 1. Before you arrive (about 15 minutes)

| Step | Link | Done when |
|---|---|---|
| Join the Slack | [ccworkshopdec18 invite](https://app.slack.com/t/ccworkshopdec18/join/cpSdPzrwqKv) | you see `#all-cc-workshop-dec-18` |
| Join the Linear workspace | [CC Workshop Dec 18 invite](https://linear.app/cc-workshop-dec-18/join/04876dd6d98d0126ca29d813f8ded8c2?s=5) | you see one project per team |
| Install Claude Code | [setup guide](https://docs.claude.com/en/docs/claude-code/setup) | `claude --version` works and you're signed in |
| Install Herdr (optional) | [herdr.dev/download](https://herdr.dev/download/) | the Herdr app opens |

Step-by-step instructions for each (macOS, Windows, Linux): **[ONBOARDING.md](ONBOARDING.md)**.
You don't need to install 0 A.D. or clone this repo to play: the matches run on the organiser's machine.

## 2. On the day: get on a team (2 minutes)

1. Scan the QR code, or open **<https://arena.gameplan-science.com/join>**.
2. Type your first name and pick a team with room, or tap **Put me anywhere**.
3. You land on your **team page**. Bookmark it: it has your teammates, your Slack channel, your Linear project
   and the **prompt box**.

| Team page | Slack channel |
|---|---|
| [Rome](https://arena.gameplan-science.com/team/rome) | `#team-rome` |
| [Athens](https://arena.gameplan-science.com/team/athens) | `#team-athens` |
| [Sparta](https://arena.gameplan-science.com/team/sparta) | `#team-sparta` |
| [Gaul](https://arena.gameplan-science.com/team/gaul) | `#team-gaul` |
| [Carthage](https://arena.gameplan-science.com/team/carthage) | `#team-carthage` |
| [Persia](https://arena.gameplan-science.com/team/persia) | `#team-persia` |
| [Maurya](https://arena.gameplan-science.com/team/maurya) | `#team-maurya` |
| [Britain](https://arena.gameplan-science.com/team/britain) | `#team-britain` |

Each team also has a Linear project with the same name.

## 3. How the game works

**A round is a match, then a review. We play six rounds.**

- **The match, about 5 minutes.** All eight bots play at once, on fast-forward: 5 of our minutes are about
  40 game minutes, so it's a real war. Fog of war applies: your bot sees only what its units see.
- **The review, 5 minutes.** Everything about the match is revealed on the [round page](https://arena.gameplan-science.com/rounds):
  every team's prompt, the code its engineer wrote, the full map with the fights, the timeline and every
  team's stats. Then you send your next prompt, and the next match starts by itself.

**How you win.** A team is out when it has **no soldiers and no civic centre**: kill the army, then break
the capital. If time runs out first, the [standings](https://arena.gameplan-science.com/standings) decide, in this order:

1. rounds won
2. points per match (8 for first of 8, down to 1 for last)
3. infantry kills
4. civilian kills
5. civic centres destroyed

A kill counts whoever made it: units, towers, or a civic centre's arrows.

## 4. Send a prompt

On your team page, write your strategy in plain words and press **Send prompt**. Your engineer builds and
tests the bot in 1–2 minutes, and it plays the next match.

- **The last prompt your team sends before the match is the one that plays.** Decide together; one person sends.
- **Send it in the first two minutes of the review.** A prompt sent later plays in the match after next.
- Your prompt stays hidden while its round plays, and goes public with everyone else's when the match ends.
  Don't put personal information in it.
- At most 8,000 characters. No Python needed: the engineer writes the code.

### What a good prompt looks like

> Villagers nonstop to 45: 45% food, 40% wood, the rest stone. Build a house whenever there's room for fewer
> than 12 more people. Three barracks by 6:00. Spearmen and slingers, nonstop. At 12:00, attack their civic
> centre with everything except 15 guards. When it falls, split into groups and hunt every building you've seen.
> If our army is wiped, go back to villagers and barracks and rebuild.

- **Numbers and times.** "Push at 12:00 with 45 soldiers" can be built. "Attack when strong" can't.
- **An opening, a second move and an endgame.** Bots that win the fight often forget to finish the enemy off.
- **A plan for when it goes wrong.** Teams that don't say "rebuild" stop playing after their first lost fight.
- **Learn from the reveal.** In our test, Rome lost four rounds, read the winner's prompt, saw it had no army
  until minute 11, and raided its villagers at 6:30. Rome won the last two rounds.
- **Give clever rules limits.** "Villagers hide in the civic centre when raiders come near" made our
  villagers hide all match: the arrows killed 266 raiders, and we still lost, because nobody gathered food.
  Say who, how many, and for how long.

### What not to do

- Don't write Python: describe the strategy.
- Don't send in the last 10 seconds of the review, and don't each send one.
- Don't send villagers to hunt: they can't. Food comes from berries and farms; cavalry hunts.
- Don't panic when your army dies: you're only out with no soldiers **and** no civic centre. Rebuild.

## 5. Work as a team: Slack and Linear

- **Slack (`#team-<nation>`) is the conversation.** Debate, paste links from the reveal ("Persia rushed at
  6:00"), draft the prompt together, and agree who sends it.
- **Linear (your team's project) is the plan.** One issue per idea ("Raid their workers at 7:00", "Never stop
  training soldiers"). After each round, write one line on what worked and what didn't: it's your team's
  memory between rounds. Keep to 12 issues or fewer, with their status up to date.
- **Rotate three roles each round:** the **scout** reads the other teams' prompts, the **analyst** reads your
  stats and rejected orders, the **writer** owns the prompt and sends it.
- Want your own Claude Code to help? Connect Linear to it with `/mcp`, open it in a clone of this repo, and ask
  *"Read AGENTS.md and the last round's reveal, then help us write a better prompt."*

---

## Everything on arena.gameplan-science.com

| Page | What it's for |
|---|---|
| [/join](https://arena.gameplan-science.com/join) | Pick your team |
| [/team/&lt;nation&gt;](https://arena.gameplan-science.com/team/rome) | Your team's home: teammates, Slack, Linear, prompt box, your fogged map, your bot's status |
| [/live](https://arena.gameplan-science.com/live) | The live match: map, kill feed, standings, every team's growth (on a desktop: a full view with tooltips) |
| [/spectate](https://arena.gameplan-science.com/spectate) | The projector view |
| [/rounds](https://arena.gameplan-science.com/rounds) | Each finished round: results, every prompt, every bot's code, the map of the fights, the timeline, rejected orders |
| [/standings](https://arena.gameplan-science.com/standings) | The tournament table |
| [/report](https://arena.gameplan-science.com/report) | Report a bug: it goes straight to the organiser |
| [/docs](https://arena.gameplan-science.com/docs) | Interactive API docs |
| [/bot/AGENTS.md](https://arena.gameplan-science.com/bot/AGENTS.md) | The rules your engineer follows |
| [/bot/starter/general.py](https://arena.gameplan-science.com/bot/starter/general.py) | The starter bot every engineer builds on |

### APIs (no key needed)

```bash
export ARENA_URL=https://arena.gameplan-science.com
curl -sS "$ARENA_URL/api/state?team=rome"          # your team's fogged view during a match
curl -sS "$ARENA_URL/api/errors?team=rome"         # your bot's rejected orders and errors
curl -sS "$ARENA_URL/api/prompts?team=rome"        # your prompts and their status: queued, writing, ready, failed
curl -sS "$ARENA_URL/api/rounds/1/prompts"         # every team's prompt for round 1 (after its match)
curl -sS "$ARENA_URL/api/rounds/1/bots"            # every team's bot code for round 1 (after its match)
curl -sS "$ARENA_URL/api/tournament/standings"     # the standings
curl -sS -H 'Content-Type: application/json' \
  -d '{"sql": "SELECT * FROM leaderboard", "format": "json"}' "$ARENA_URL/api/data/sql"   # SQL over finished games
```

- Data: tables, columns and examples in **[docs/DATA.md](docs/DATA.md)**; CSV and Parquet exports at
  `/api/data/export/<table>.csv`; a starter dashboard in **[notebooks/arena_starter.ipynb](notebooks/arena_starter.ipynb)**.
- Live data is fogged and covers only your own team; the SQL data holds finished matches only.

## In this repo

| File | What it is |
|---|---|
| [ONBOARDING.md](ONBOARDING.md) | Setup steps for Slack, Linear, Claude Code and Herdr |
| [AGENTS.md](AGENTS.md) | How a bot works: the `act(view)` contract, orders, resource nodes, gotchas |
| [factions/README.md](factions/README.md) | Sending prompts, and what happens to them |
| [factions/_template/general.py](factions/_template/general.py) | The starter bot |
| [arena/catalog.json](arena/catalog.json) | Every unit each civilisation can train, generated from 0 A.D. Release 28 |
| [docs/SPEC.md](docs/SPEC.md) | The bot contract in full |
| [docs/DATA.md](docs/DATA.md) | The public SQL database |
| [docs/examples/](docs/examples/) | A small bot, and a script to watch your team's view |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Suggesting changes: issues and pull requests welcome; only the organiser merges |
| [docs/ORGANISERS.md](docs/ORGANISERS.md) | For organisers: how prompts become bots, the runbook, CI |

Want to iterate offline? `git clone https://github.com/CC-Workshop-Dec-18/ultimate_0ad.git`

## About 0 A.D.

- [play0ad.com](https://play0ad.com/): the game, free and open source, by Wildfire Games
- [Game info](https://play0ad.com/game-info/): civilisations, units and buildings
- [Release 28 notes](https://play0ad.com/new-release-0-a-d-release-28-boiorix/): the version we play
- [Gameplay manual](https://gitea.wildfiregames.com/0ad/0ad/wiki/GameplayManual): economy, combat, phases
- [Download](https://play0ad.com/download/): only to watch replays or play yourself; get Release 28
  (the round page has each match's replay)
- [Wildfire Games forum](https://wildfiregames.com/forum/)

The game in one paragraph: villagers gather food, wood, stone and metal; houses raise your population
limit; barracks train soldiers; the civic centre trains villagers and shoots arrows at enemies nearby.
Spearmen are strong against cavalry; fast cavalry is good at running down archers and slingers.

## Tools

- [Claude Code docs](https://code.claude.com/docs/en/overview) · [setup](https://docs.claude.com/en/docs/claude-code/setup)
- [Herdr docs](https://herdr.dev/docs/): run several Claude Code agents side by side
- [Linear docs](https://linear.app/docs) · [Slack help](https://slack.com/help)

Something broken or confusing? **[Report a bug](https://arena.gameplan-science.com/report)**, or post in Slack.
