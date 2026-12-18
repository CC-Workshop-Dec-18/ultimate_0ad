"""Docs for the public SQL database, generated from the real schema.

Table and column names and types come from a real `arena_public.db` built by
`arena.public_db.build_public_db` (read with `PRAGMA table_info`). Only the
meanings and units below are written by hand. `web/tests/test_api_docs.py` fails if a
real column has no meaning here, if a meaning names a column that does not exist,
or if `docs/DATA.md` is out of date. Regenerate with:

    python -m web.data_docs > docs/DATA.md
"""

from __future__ import annotations

import sqlite3
import sys
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@dataclass(frozen=True)
class ColumnDoc:
    meaning: str
    unit: str = ""


@dataclass(frozen=True)
class TableDoc:
    meaning: str
    columns: Mapping[str, ColumnDoc]


@dataclass(frozen=True)
class ColumnSchema:
    name: str
    sql_type: str
    is_primary_key: bool


@dataclass(frozen=True)
class TableSchema:
    name: str
    columns: tuple[ColumnSchema, ...]


@dataclass(frozen=True)
class ExampleQuery:
    title: str
    sql: str
    note: str = ""


VISIBILITY = (
    "Everyone (no key needed) sees **every row**. The database holds "
    "**ended matches only**: a live match never appears, so there is no fog to apply here "
    "and nothing about a game in progress can leak. The `prompts` and `bots` tables hold the prompts and the "
    "bot code of **revealed rounds only** (rounds whose match has ended): never the next round's prompts or the "
    "bot of the match in play. Live, fogged data (your units, rejected orders) is on `/api/state` and "
    "`/api/errors` instead."
)

ANALYST_QUICK_START = """```bash
export ARENA_URL=https://arena.gameplan-science.com
curl -sS -o arena.db "$ARENA_URL/data/arena_public.db"      # every table, one SQLite file (re-download when /api/data/revision changes)
sqlite3 arena.db "SELECT team, author, sent_at, played, text FROM prompts WHERE round = 3 ORDER BY team, sent_at"   # every team's round-3 prompts
sqlite3 arena.db "SELECT round, slot, infantry_killed FROM team_match_results_public WHERE kind = 'live' ORDER BY round, infantry_killed DESC"   # infantry kills per round
duckdb -c "SELECT round, team, origin, length(source) FROM '$ARENA_URL/data/bots.parquet' ORDER BY round, team"   # DuckDB reads the URL itself
```
Every file, with its size: `/data/` (or `/data/index.json`). Each is built once per revision and cached."""

_MATCH_ID = ColumnDoc("Match id, joins `matches_public.match_id`.")
_TOURNAMENT_ID = ColumnDoc("Tournament id, joins `tournaments_public.id`. Empty for scrims.")
_TEAM_ID = ColumnDoc("Stable id of the team (`workshop_teams_public.team_id`). Stats follow it. Since teams are nations (migration 007) it is one id per nation; older self-named teams keep their own ids.")
_TEAM_NAME = ColumnDoc("Team name: the nation (`Rome`, `Carthage`, ...); a self-named team from before migration 007 keeps the name it chose.")
_MEMBERS = ColumnDoc("The people on the team, comma separated (the names they entered on /join).")
_KIND = ColumnDoc("`live` (main game) or `scrimmage` (practice lane); records are kept apart per kind.")
_SLUG = ColumnDoc("Team slug (`rome`, `gaul`, ...). Your own team is the slug on your team page `/team/<slug>`.")
_ISO_TIME = "ISO 8601 UTC"
_GAMES = ColumnDoc("Games counted.", "games")
_WINS = ColumnDoc("Games won.", "games")
_LOSSES_GAMES = ColumnDoc("Games lost.", "games")
_DRAWS = ColumnDoc("Games drawn (ended by the time cap with no winner).", "games")
_PROVISIONAL = ColumnDoc("1 while the team has not yet played every rival the quota number of times (rank may move a lot), else 0.", "0/1")
_MEASURED = " Empty when not measured (games from before the tournament statistics)."
_ENGINE_STATS = {
    "units_killed": ColumnDoc("Enemy units killed (engine statistics)." + _MEASURED, "units"),
    "units_lost": ColumnDoc("Own units lost." + _MEASURED, "units"),
    "buildings_destroyed": ColumnDoc("Enemy buildings destroyed." + _MEASURED, "buildings"),
    "buildings_lost": ColumnDoc("Own buildings lost." + _MEASURED, "buildings"),
    "units_trained": ColumnDoc("Units trained." + _MEASURED, "units"),
    "buildings_built": ColumnDoc("Buildings constructed." + _MEASURED, "buildings"),
    "food_gathered": ColumnDoc("Food gathered." + _MEASURED, "resource units"),
    "wood_gathered": ColumnDoc("Wood gathered." + _MEASURED, "resource units"),
    "stone_gathered": ColumnDoc("Stone gathered." + _MEASURED, "resource units"),
    "metal_gathered": ColumnDoc("Metal gathered." + _MEASURED, "resource units"),
    "food_spent": ColumnDoc("Food spent (training, building, research)." + _MEASURED, "resource units"),
    "wood_spent": ColumnDoc("Wood spent." + _MEASURED, "resource units"),
    "stone_spent": ColumnDoc("Stone spent." + _MEASURED, "resource units"),
    "metal_spent": ColumnDoc("Metal spent." + _MEASURED, "resource units"),
    "peak_population": ColumnDoc("Highest population reached." + _MEASURED, "units"),
}
_MAIN_METRICS = {
    "infantry_killed": ColumnDoc("Enemy infantry this team killed (main metric 1): citizen and champion infantry and infantry heroes, not cavalry, siege or ships. A kill counts for the killer's team, whatever made it: units, towers or a civic centre's arrows (so a team that holds its civic centre against an attack can top this)." + _MEASURED, "units"),
    "civilians_killed": ColumnDoc("Enemy civilians this team killed: women, traders, any unit that is not infantry, cavalry, siege or a ship (main metric 2)." + _MEASURED, "units"),
    "civic_centres_destroyed": ColumnDoc("Enemy civic centres this team destroyed or captured (main metric 3). A civic centre a defeated team hands to Gaia counts for nobody." + _MEASURED, "buildings"),
}

_REVEAL_TABLE_DOCS = {
    "prompts": TableDoc(
        "Every prompt a team sent for a **revealed** round (its match has ended), oldest first. A round's prompts appear "
        "when its match ends; prompts for the round being played are never here.",
        {
            "prompt_id": ColumnDoc("Prompt id."),
            "tournament_id": _TOURNAMENT_ID,
            "round": ColumnDoc("The round the prompt was for."),
            "team": ColumnDoc("Team slug (`rome`, `gaul`, ...)."),
            "author": ColumnDoc("Who sent it (the name they gave)."),
            "sent_at": ColumnDoc("When it was sent.", "UTC, ISO 8601"),
            "text": ColumnDoc("The prompt."),
            "played": ColumnDoc("1 if this prompt became the team's bot in that round, else 0 (a later prompt won, or it was not built in time)."),
        },
    ),
    "bots": TableDoc(
        "The bot each team played in a **revealed** round: one row per team per round whose match has ended "
        "(rounds of the current tournament; older tournaments' bots are on their git branches).",
        {
            "tournament_id": _TOURNAMENT_ID,
            "round": ColumnDoc("Round number."),
            "team": ColumnDoc("Team slug."),
            "sha": ColumnDoc("SHA-256 of the uploaded bot (empty for the starter bot)."),
            "origin": ColumnDoc("`prompt` (built from one of the team's prompts), `upload` (an organiser upload), `starter` (the house bot) or `idle`."),
            "file": ColumnDoc("The bot's main file: `strategy.py` (`general.py` in older uploads)."),
            "source": ColumnDoc("That file's text (empty when longer than 100 KB or unreadable)."),
            "bytes": ColumnDoc("That file's size.", "bytes"),
        },
    ),
}

TABLE_DOCS: Mapping[str, TableDoc] = {
    "meta": TableDoc(
        "Facts about this copy of the database. Poll `public_revision` (or `GET /api/data/revision`) to know when new results land.",
        {
            "name": ColumnDoc("Setting name: `public_revision`, `built_at`, `standings_quota`, `standings_shrink`."),
            "value": ColumnDoc("Setting value, as text."),
        },
    ),
    "tournaments_public": TableDoc(
        "One row per tournament.",
        {
            "id": ColumnDoc("Tournament id."),
            "name": ColumnDoc("Display name."),
            "status": ColumnDoc("`draft`, `running` or `ended`."),
            "started_at": ColumnDoc("When it started.", _ISO_TIME),
            "ended_at": ColumnDoc("When it ended (empty while running).", _ISO_TIME),
        },
    ),
    "matches_public": TableDoc(
        "One row per ended match.",
        {
            "match_id": ColumnDoc("Match id."),
            "kind": ColumnDoc("`live` (the main game on the projector, real time), `scrimmage` (the fast headless practice lane) or `headless` (background tournament games)."),
            "tournament_id": _TOURNAMENT_ID,
            "round": ColumnDoc("Workshop round number."),
            "pairing_id": ColumnDoc("Tournament pairing this game belongs to, if any."),
            "map": ColumnDoc("Map name."),
            "seed": ColumnDoc("Map random seed."),
            "ended_by": ColumnDoc("`win` (one team conquered the rest) or `cap` (the time limit ran out)."),
            "duration_s": ColumnDoc("Game length.", "game seconds"),
            "ended_at": ColumnDoc("When the match ended.", _ISO_TIME),
            "winner": ColumnDoc("Winning team slug, empty on a draw."),
        },
    ),
    "team_results": TableDoc(
        "One row per team per ended match: the final score line.",
        {
            "match_id": _MATCH_ID,
            "kind": ColumnDoc("Copy of `matches_public.kind`."),
            "tournament_id": _TOURNAMENT_ID,
            "slug": _SLUG,
            "name": ColumnDoc("Team display name."),
            "civ": ColumnDoc("0 A.D. civilisation code (`rome`, `gaul`, `spart`, ...)."),
            "version_no": ColumnDoc("Which of the team's accepted bot uploads played (1 = first)."),
            "placement": ColumnDoc("Finishing place, 1 = winner.", "rank"),
            "result": ColumnDoc("`win`, `loss` or `eliminated` (lost every unit and civic centre)."),
            "kills": ColumnDoc("Enemy units killed.", "units"),
            "losses": ColumnDoc("Own units lost.", "units"),
            "gathered": ColumnDoc("food + wood + stone + metal gathered.", "resource units"),
            "food": ColumnDoc("Food gathered.", "resource units"),
            "wood": ColumnDoc("Wood gathered.", "resource units"),
            "stone": ColumnDoc("Stone gathered.", "resource units"),
            "metal": ColumnDoc("Metal gathered.", "resource units"),
            "pop_peak": ColumnDoc("Highest population reached.", "units"),
            "army_peak": ColumnDoc("Highest number of military units at once.", "units"),
            "buildings_peak": ColumnDoc("Highest number of buildings at once.", "buildings"),
            "cc_destroyed": ColumnDoc("Enemy civic centres destroyed.", "buildings"),
            "cc_lost": ColumnDoc("Own civic centres lost.", "buildings"),
        },
    ),
    "team_series": TableDoc(
        "Time series per team per ended match, one row per sample. Counters (`food` ... `kills`, `cc_*`) are running totals; `pop`, `army`, `buildings` are the count at that moment.",
        {
            "match_id": _MATCH_ID,
            "slug": _SLUG,
            "t_game": ColumnDoc("Game time of the sample.", "game seconds"),
            "food": ColumnDoc("Food gathered so far.", "resource units"),
            "wood": ColumnDoc("Wood gathered so far.", "resource units"),
            "stone": ColumnDoc("Stone gathered so far.", "resource units"),
            "metal": ColumnDoc("Metal gathered so far.", "resource units"),
            "gathered": ColumnDoc("All four resources gathered so far.", "resource units"),
            "pop": ColumnDoc("Population at this moment.", "units"),
            "army": ColumnDoc("Military units at this moment.", "units"),
            "buildings": ColumnDoc("Buildings at this moment.", "buildings"),
            "kills": ColumnDoc("Enemy units killed so far.", "units"),
            "losses": ColumnDoc("Own units lost so far.", "units"),
            "cc_destroyed": ColumnDoc("Enemy civic centres destroyed so far.", "buildings"),
            "cc_lost": ColumnDoc("Own civic centres lost so far.", "buildings"),
        },
    ),
    "version_summary": TableDoc(
        "How each accepted bot version of each team did in a tournament.",
        {
            "tournament_id": _TOURNAMENT_ID,
            "slug": _SLUG,
            "version": ColumnDoc("Bot version number (1 = first accepted upload)."),
            "accepted_at": ColumnDoc("When that upload was accepted.", _ISO_TIME),
            "games": _GAMES,
            "wins": _WINS,
            "losses": _LOSSES_GAMES,
            "draws": _DRAWS,
            "win_rate": ColumnDoc("wins / games.", "fraction 0..1"),
            "mean_kills": ColumnDoc("Average enemy units killed per game.", "units per game"),
            "mean_losses": ColumnDoc("Average own units lost per game.", "units per game"),
            "mean_gathered": ColumnDoc("Average resources gathered per game.", "resource units per game"),
        },
    ),
    "head_to_head": TableDoc(
        "Old round-robin league: each team against each rival (not used to score the workshop tournament).",
        {
            "tournament_id": _TOURNAMENT_ID,
            "slug": _SLUG,
            "rival": ColumnDoc("The other team's slug."),
            "my_version": ColumnDoc("This team's bot version counted."),
            "rival_version": ColumnDoc("The rival's bot version counted."),
            "games": _GAMES,
            "wins": _WINS,
            "losses": _LOSSES_GAMES,
            "draws": _DRAWS,
            "pair_rate": ColumnDoc("Win rate against this rival, draws count half, pulled toward 0.5 for small samples (`standings_shrink` pseudo-games).", "fraction 0..1"),
            "kills_for": ColumnDoc("Units this team killed in these games.", "units"),
            "kills_against": ColumnDoc("Units the rival killed in these games.", "units"),
            "provisional": ColumnDoc("1 while fewer than `standings_quota` games were played against this rival.", "0/1"),
        },
    ),
    "leaderboard": TableDoc(
        "The old round-robin league table (practice data, not the workshop tournament). The tournament is scored only by "
        "`tournament_standings`: rounds won, then placement points, then infantry killed, civilians killed, civic centres destroyed.",
        {
            "tournament_id": _TOURNAMENT_ID,
            "rank": ColumnDoc("Position, 1 = top.", "rank"),
            "slug": _SLUG,
            "name": ColumnDoc("Team display name."),
            "version": ColumnDoc("Bot version the standings use (the newest accepted)."),
            "score": ColumnDoc("Mean pair_rate over all rivals.", "fraction 0..1"),
            "wins": _WINS,
            "losses": _LOSSES_GAMES,
            "draws": _DRAWS,
            "games": _GAMES,
            "games_vs_each_min": ColumnDoc("Fewest games played against any one rival.", "games"),
            "kill_diff_per_game": ColumnDoc("(kills - units lost) per game.", "units per game"),
            "provisional": _PROVISIONAL,
        },
    ),
    "leaderboard_history": TableDoc(
        "The leaderboard after each ended match, for rank-over-time charts.",
        {
            "tournament_id": _TOURNAMENT_ID,
            "seq": ColumnDoc("Step number: the leaderboard after the seq-th match."),
            "match_id": _MATCH_ID,
            "round": ColumnDoc("Workshop round of that match."),
            "ended_at": ColumnDoc("When that match ended.", _ISO_TIME),
            "slug": _SLUG,
            "rank": ColumnDoc("Rank at that step.", "rank"),
            "score": ColumnDoc("Score at that step.", "fraction 0..1"),
            "provisional": _PROVISIONAL,
        },
    ),
    "tournament_rounds_public": TableDoc(
        "Rounds of each tournament.",
        {
            "tournament_id": _TOURNAMENT_ID,
            "n": ColumnDoc("Round number."),
            "status": ColumnDoc("`open` or `closed`."),
            "opened_at": ColumnDoc("When the round opened.", _ISO_TIME),
            "closed_at": ColumnDoc("When the round closed.", _ISO_TIME),
        },
    ),
    "workshop_teams_public": TableDoc(
        "One row per team. The teams are the nations: a row is created when a nation's first person joins on /join, and its members are the people on it now. Retired self-named teams (before migration 007) stay, with `removed` = 1.",
        {
            "team_id": _TEAM_ID,
            "name": _TEAM_NAME,
            "members": _MEMBERS,
            "nation": ColumnDoc("The team slug (`rome`, `carthage`, ...); empty for a retired team or one nobody is on."),
            "removed": ColumnDoc("1 for a retired team (its history stays).", "0/1"),
            "created_at": ColumnDoc("When its first person joined.", _ISO_TIME),
        },
    ),
    "team_match_results_public": TableDoc(
        "One row per nation slot per ended match (main and scrimmage), tied to the team of people that played it. The unit of team statistics.",
        {
            "match_id": _MATCH_ID,
            "kind": _KIND,
            "team_id": ColumnDoc("Team of people that played (`workshop_teams_public.team_id`); empty for the house starter bot or games from before teams joined."),
            "team_name": ColumnDoc("That team's name (empty for the house bot)."),
            "members": _MEMBERS,
            "slot": ColumnDoc("Nation slot played in this match (`rome`, `gaul`, ...). Since migration 007 a team always plays its own nation."),
            "civ": ColumnDoc("0 A.D. civilisation code played (`rome`, `spart`, ...)."),
            "version_no": ColumnDoc("Which of the team's bots played: 1, 2, ... in order of first appearance; 0 = house starter bot."),
            "placement": ColumnDoc("Finishing place, 1 = winner.", "rank"),
            "result": ColumnDoc("`win`, `loss` or `eliminated`."),
            "score": ColumnDoc("Share of rivals outlasted: 1.0 for the winner down to 0.0 for the first out.", "fraction 0..1"),
            "eliminated_t": ColumnDoc("When the team was eliminated (empty if it was not).", "game seconds"),
            "ended_at": ColumnDoc("When the match ended.", _ISO_TIME),
            "tournament_id": ColumnDoc("Tournament of rounds this match belongs to; empty for games outside a tournament."),
            "round": ColumnDoc("Round number in the tournament (1, 2, ...)."),
            "points": ColumnDoc("Placement points: teams in the match - placement + 1 (8 for first of 8, 1 for last).", "points"),
            "ended_by": ColumnDoc("`win` (conquest) or `cap` (time cap: placement by the score tiebreak)."),
            **_ENGINE_STATS,
            **_MAIN_METRICS,
        },
    ),
    "team_records": TableDoc(
        "Each team of people's record, main game (`live`) and practice lane (`scrimmage`) on separate rows.",
        {
            "team_id": _TEAM_ID,
            "name": _TEAM_NAME,
            "members": _MEMBERS,
            "kind": _KIND,
            "games": _GAMES,
            "wins": _WINS,
            "losses": ColumnDoc("Games not won (lost or eliminated).", "games"),
            "average_score": ColumnDoc("Mean `score` (share of rivals outlasted).", "fraction 0..1"),
            "average_placement": ColumnDoc("Mean finishing place.", "rank"),
            "best_placement": ColumnDoc("Best finishing place.", "rank"),
            "nations": ColumnDoc("Nations played, comma separated, in order of first play."),
            "last_played_at": ColumnDoc("When its latest counted match ended.", _ISO_TIME),
        },
    ),
    "team_version_records": TableDoc(
        "Each team's record per bot version and kind: did the new upload do better?",
        {
            "team_id": _TEAM_ID,
            "name": _TEAM_NAME,
            "kind": _KIND,
            "version_no": ColumnDoc("Bot version: 1, 2, ... by first appearance; 0 = house starter bot."),
            "games": _GAMES,
            "wins": _WINS,
            "losses": ColumnDoc("Games not won (lost or eliminated).", "games"),
            "average_score": ColumnDoc("Mean share of rivals outlasted.", "fraction 0..1"),
            "first_played_at": ColumnDoc("When this version's first counted match ended.", _ISO_TIME),
            "last_played_at": ColumnDoc("When its latest counted match ended.", _ISO_TIME),
        },
    ),
    "tournament_standings": TableDoc(
        "Cumulative standings of each tournament of rounds, one row per team (nation slot, people on it or not) and kind "
        "(`live` main matches; `scrimmage` kept apart). Ranked by rounds won, then points, then infantry killed, "
        "civilians killed, civic centres destroyed. The same table as `GET /api/tournament/standings`.",
        {
            "tournament_id": ColumnDoc("Tournament id (`team_match_results_public.tournament_id`)."),
            "kind": _KIND,
            "rank": ColumnDoc("Place in the standings, 1 = leader.", "rank"),
            "slot": _SLUG,
            "team_id": ColumnDoc("The team of people on this nation now (`workshop_teams_public.team_id`); empty if nobody joined it."),
            "name": ColumnDoc("The nation (`Rome`, `Gaul`, ...)."),
            "members": ColumnDoc("The people on the team now, comma separated (empty if nobody joined it)."),
            **{name: ColumnDoc("Summed over the matches: " + doc.meaning[0].lower() + doc.meaning[1:], doc.unit) for name, doc in _MAIN_METRICS.items()},
            "rounds_won": ColumnDoc("Rounds won (main metric 4).", "games"),
            "matches": ColumnDoc("Matches played in this tournament.", "games"),
            "wins": _WINS,
            "points": ColumnDoc("Placement points summed over the matches.", "points"),
            "average_placement": ColumnDoc("Mean finishing place.", "rank"),
            "best_placement": ColumnDoc("Best finishing place.", "rank"),
            "average_score": ColumnDoc("Mean share of rivals outlasted.", "fraction 0..1"),
            **{name: ColumnDoc("Summed over the matches: " + doc.meaning[0].lower() + doc.meaning[1:], doc.unit) for name, doc in _ENGINE_STATS.items() if name != "peak_population"},
            "resources_spent": ColumnDoc("Food + wood + stone + metal spent, summed." + _MEASURED, "resource units"),
            "peak_population": ColumnDoc("Highest population reached in any match." + _MEASURED, "units"),
            "eliminations": ColumnDoc("Matches in which the team was eliminated.", "games"),
            "average_eliminated_t": ColumnDoc("Mean game time of elimination, over the matches it was eliminated in.", "game seconds"),
            "versions": ColumnDoc("Bot versions that played, comma separated (1, 2, ...; 0 = house starter bot)."),
            "nations": ColumnDoc("Nations played, comma separated, in order of first play."),
        },
    ),
    **_REVEAL_TABLE_DOCS,
}

# Replace 'gaul' with your own team's slug (the one in /team/<slug>).
EXAMPLE_QUERIES: tuple[ExampleQuery, ...] = (
    ExampleQuery(
        "My army over time (last match)",
        "SELECT t_game, army, pop\n"
        "FROM team_series\n"
        "WHERE slug = 'gaul'\n"
        "  AND match_id = (SELECT match_id FROM matches_public ORDER BY ended_at DESC LIMIT 1)\n"
        "ORDER BY t_game",
    ),
    ExampleQuery(
        "Resources gathered per minute",
        "SELECT match_id, CAST(t_game / 60 AS INTEGER) AS minute,\n"
        "       MAX(gathered) - MIN(gathered) AS gathered_this_minute\n"
        "FROM team_series\n"
        "WHERE slug = 'gaul'\n"
        "GROUP BY match_id, minute\n"
        "ORDER BY match_id, minute",
        "`gathered` is a running total, so the per-minute amount is the rise within that minute.",
    ),
    ExampleQuery(
        "My kills and losses per match",
        "SELECT m.ended_at, r.match_id, r.result, r.placement, r.kills, r.losses,\n"
        "       r.kills - r.losses AS kill_diff\n"
        "FROM team_results AS r JOIN matches_public AS m USING (match_id)\n"
        "WHERE r.slug = 'gaul'\n"
        "ORDER BY m.ended_at",
    ),
    ExampleQuery(
        "Round results: who won each round",
        "SELECT m.round, r.slug, COUNT(*) AS games,\n"
        "       SUM(r.result = 'win') AS wins, AVG(r.placement) AS mean_place\n"
        "FROM team_results AS r JOIN matches_public AS m USING (match_id)\n"
        "WHERE m.round IS NOT NULL\n"
        "GROUP BY m.round, r.slug\n"
        "ORDER BY m.round, wins DESC, mean_place",
    ),
    ExampleQuery(
        "Teams of people: main game and practice side by side",
        "SELECT name, members, kind, games, wins, losses, ROUND(average_score, 2) AS avg_score\n"
        "FROM team_records\n"
        "ORDER BY kind, wins DESC, average_score DESC",
        "`kind = 'live'` is the main game on the projector; `scrimmage` is the fast practice lane.",
    ),
    ExampleQuery(
        "Did our newest bot do better? (per version, practice lane)",
        "SELECT version_no, games, wins, ROUND(average_score, 2) AS avg_score\n"
        "FROM team_version_records\n"
        "WHERE name = 'Red Wolves' AND kind = 'scrimmage'\n"
        "ORDER BY version_no",
        "Replace `'Red Wolves'` with your team name.",
    ),
    ExampleQuery(
        "Tournament standings (main matches)",
        "SELECT rank, name, infantry_killed, civilians_killed, civic_centres_destroyed, rounds_won, points,\n"
        "       units_killed, units_lost, members\n"
        "FROM tournament_standings\n"
        "WHERE kind = 'live'\n"
        "  AND tournament_id = (SELECT tournament_id FROM team_match_results_public\n"
        "                       WHERE tournament_id IS NOT NULL ORDER BY ended_at DESC LIMIT 1)\n"
        "ORDER BY rank",
    ),
    ExampleQuery(
        "Round by round: our placement, points and kills",
        "SELECT round, slot, placement, points, ended_by, units_killed, units_lost, peak_population, version_no\n"
        "FROM team_match_results_public\n"
        "WHERE team_name = 'Red Wolves' AND kind = 'live' AND tournament_id IS NOT NULL\n"
        "ORDER BY ended_at",
        "Replace `'Red Wolves'` with your team name. `ended_by = 'cap'` means the time cap decided it.",
    ),
    ExampleQuery(
        "Leaderboard with my rank highlighted",
        "SELECT rank, slug, score, wins, losses, draws, provisional,\n"
        "       slug = 'gaul' AS is_me\n"
        "FROM leaderboard\n"
        "ORDER BY tournament_id, rank",
    ),
)

REJECTED_ORDERS_RECIPE = """Rejected orders are live, per-team data, so they are **not** in this database
(it only holds ended matches). Read your team's from the live API instead (`TEAM=rome`):

```bash
curl -sS "$ARENA_URL/api/errors?team=$TEAM" \\
  | python3 -c 'import json,sys; [print(e.get("t"), e.get("source"), e.get("error")) for e in json.load(sys.stdin).get("rejects", [])]'
```

Once a round's match has ended, every team's rejects for that match are on `GET /api/rounds/<n>` (`rejects`).
"""

DUCKDB_RECIPE = """Download whole tables as Parquet (or CSV) and chart them locally with DuckDB:

```bash
export ARENA_URL=https://arena.gameplan-science.com
curl -sS -o team_series.parquet  "$ARENA_URL/api/data/export/team_series.parquet"
curl -sS -o team_results.parquet "$ARENA_URL/api/data/export/team_results.parquet"
```

```python
import duckdb  # pip install duckdb

army = duckdb.sql(\"\"\"
    SELECT match_id, t_game / 60 AS minute, army
    FROM 'team_series.parquet' WHERE slug = 'gaul' ORDER BY match_id, t_game
\"\"\").df()
army.pivot(index="minute", columns="match_id", values="army").plot(title="My army")  # needs pandas + matplotlib
```

Refresh only when `GET /api/data/revision` changes. For live numbers during a match use `GET /api/state`
(or the `/ws` stream) instead: the database only fills in when a match ends.
"""


TOURNAMENT_RECIPE = """Every round is a match (fog on) then a review. When a round's match ends, everything
about it opens to every key, forever: these JSON routes (any team, spectator or admin key) and the page
`/rounds/<n>` (or `/t/<key>/rounds/<n>`). Before its match has ended a round answers **409**.

- `GET /api/rounds`: stage (`idle`, `match`, `review`, `finished`), round x of total, the review countdown,
  and one row per round so far.
- `GET /api/rounds/<n>`: the omniscient post-match view: each team's stats, the timeline, army positions
  over time and the fights (where units fell), every team's rejected orders, and the replay link.
- `GET /api/rounds/<n>/bots`: the source of every bot pinned for round n (team name, members, nation, civ,
  upload hash, `strategy.py` and any other files). Uploads made later play the next match, not this one.
- `GET /api/tournament/standings`: the cumulative standings (same numbers as `tournament_standings`).

Per tournament (every tournament, not only the running one; no key; revealed data is cached as immutable):

- `GET /api/tournaments`: every tournament, newest first (the running one first): state (`live`, `setup`,
  `finished`), rounds played, the leader.
- `GET /api/tournaments/<id>`: the leaderboard (the one ranking rule), the running totals after each round of
  rounds won, infantry kills, civilian kills and civic centres destroyed per team, the rounds and the teams.
- `GET /api/tournaments/<id>/rounds/<n>`: one finished round: every team's stats, its prompt and a link to its bot.
- `GET /api/tournaments/<id>/rounds/<n>/bots/<slug>`: that team's bot files for that round, with their source.
- `GET /api/tournaments/<id>/prompts?team=<slug>`: every prompt a team sent, by round: who, when (UTC), the text
  (once the round is revealed), which one played, and what the engineer built (status, time, cost, code).

The organiser's full database (`ARENA_DB`, default `data/arena.db`) holds the same per-match rows with the
upload hashes, for dashboards: `team_match_results` (one row per slot per ended match, migration 005, 006 and
008 columns) and the view `tournament_standings` (per tournament, kind and team = nation slot). The main metrics
are `infantry_killed`, `civilians_killed`, `civic_centres_destroyed`, `rounds_won`; the rank follows rounds won,
then points, then the three kill metrics.
For example:

```sql
SELECT s.tournament_id, s.slot, s.infantry_killed, s.civilians_killed, s.civic_centres_destroyed,
       s.rounds_won, s.points
FROM tournament_standings AS s
WHERE s.kind = 'live'
ORDER BY s.tournament_id, s.rounds_won DESC, s.points DESC, s.infantry_killed DESC,
         s.civilians_killed DESC, s.civic_centres_destroyed DESC;
```

Teams and people in the full database (migration 007; not in the public database, which shows names only):

- `workshop_teams`: one row per team. The teams are the nations: `name` = the nation (`Rome`), `key_slug` = `slot` =
  the slug (`rome`, team page `/team/rome`). The row is created when the nation's first person joins; its id is what
  `team_match_results.workshop_team_id` points at. `members_json` mirrors the people on it now. `slot` is empty while
  nobody is on it (the house bot plays it). Self-named teams from before migration 007 are kept with `removed_at` set.
- `workshop_people`: one row per person who joined: `id`, `name`, `team_slug` (the team they are on now),
  `joined_at`, `moved_at` (last admin move) and `removed_at` (admin removed them; the row stays). Names are unique
  (case and look-alike letters folded) among people not removed.

```sql
SELECT team_slug, COUNT(*) AS people, GROUP_CONCAT(name, ', ') AS names
FROM workshop_people WHERE removed_at IS NULL
GROUP BY team_slug ORDER BY people DESC;
```

The timeline is `history_events`, the time series `history_series`, army positions `snapshots` (one row per
team every few game seconds), and rejected orders `events` with `kind = 'bot'` and text `order rejected: ...`.
Nothing is ever deleted.
"""


def read_schema(database_path: Path) -> tuple[TableSchema, ...]:
    """Tables and columns (with SQL types) of a real public database, in ALL_PUBLIC_TABLES order (the revealed
    prompts and bots last, when the file has them)."""
    from arena.public_db import ALL_PUBLIC_TABLES

    connection = sqlite3.connect(f"file:{database_path}?mode=ro", uri=True)
    try:
        return tuple(
            TableSchema(
                table,
                tuple(
                    ColumnSchema(row[1], row[2] or "", bool(row[5]))
                    for row in connection.execute(f"PRAGMA table_info({table})")
                ),
            )
            for table in ALL_PUBLIC_TABLES
            if connection.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone()
        )
    finally:
        connection.close()


def build_empty_public_db(work_dir: Path) -> Path:
    """An empty but real `arena_public.db`, built by the same code the arena uses."""
    from arena import public_db
    from arena.db import connect, migrate

    history_path = work_dir / "history.db"
    connection = connect(history_path)
    try:
        migrate(connection)
        path = public_db.build_public_db(connection, work_dir / "arena_public.db").path
    finally:
        connection.close()
    output = sqlite3.connect(path)  # the web's copy adds the revealed prompts and bots (web/public_reveals.py)
    try:
        for table in public_db.REVEAL_TABLES:
            output.execute(f"CREATE TABLE {table} ({public_db.REVEAL_DDL[table]})")
        output.commit()
    finally:
        output.close()
    return path


def current_schema() -> tuple[TableSchema, ...]:
    with tempfile.TemporaryDirectory(prefix="arena-data-docs-") as work_dir:
        return read_schema(build_empty_public_db(Path(work_dir)))


def schema_doc_problems(schema: Sequence[TableSchema], docs: Mapping[str, TableDoc] = TABLE_DOCS) -> tuple[str, ...]:
    """Every real column must have a meaning, and every meaning a real column."""
    problems: list[str] = []
    real_tables = {table.name for table in schema}
    for table in schema:
        table_doc = docs.get(table.name)
        if table_doc is None:
            problems.append(f"table {table.name} has no docs")
            continue
        real_columns = {column.name for column in table.columns}
        problems.extend(f"{table.name}.{name} has no meaning" for name in sorted(real_columns - set(table_doc.columns)))
        problems.extend(f"{table.name}.{name} is documented but not in the schema" for name in sorted(set(table_doc.columns) - real_columns))
    problems.extend(f"table {name} is documented but not in the schema" for name in sorted(set(docs) - real_tables))
    return tuple(problems)


def _column_line(table: str, column: ColumnSchema, docs: Mapping[str, TableDoc]) -> str:
    column_doc = docs[table].columns[column.name]
    key_mark = " (key)" if column.is_primary_key else ""
    return f"| `{column.name}`{key_mark} | {column.sql_type} | {column_doc.unit or '—'} | {column_doc.meaning} |"


def render_tables_markdown(schema: Sequence[TableSchema], docs: Mapping[str, TableDoc] = TABLE_DOCS, heading: str = "###") -> str:
    parts: list[str] = []
    for table in schema:
        parts.append(f"{heading} `{table.name}`\n\n{docs[table.name].meaning}\n")
        parts.append("| Column | Type | Unit | Meaning |\n|---|---|---|---|")
        parts.extend(_column_line(table.name, column, docs) for column in table.columns)
        parts.append("")
    return "\n".join(parts)


def render_examples_markdown(examples: Sequence[ExampleQuery] = EXAMPLE_QUERIES) -> str:
    parts: list[str] = []
    for number, example in enumerate(examples, start=1):
        parts.append(f"**{number}. {example.title}**\n\n```sql\n{example.sql}\n```")
        if example.note:
            parts.append(example.note)
        parts.append("")
    return "\n".join(parts)


def render_data_markdown(schema: Sequence[TableSchema], docs: Mapping[str, TableDoc] = TABLE_DOCS) -> str:
    """docs/DATA.md, whole."""
    return f"""# Arena data: the public SQL database

<!-- Generated by `python -m web.data_docs > docs/DATA.md` from the real schema
     (arena/public_db.py). Do not edit by hand: a test fails if this file drifts. -->

Ask questions about finished games with read-only SQL. Same data in
the interactive API docs at `/docs` (section **Data & SQL**). No key needed.

## Analyst quick start

{ANALYST_QUICK_START}

## How to query

```bash
export ARENA_URL=https://arena.gameplan-science.com
curl -sS -H 'Content-Type: application/json' \\
  -d '{{"sql": "SELECT slug, wins, score FROM leaderboard ORDER BY rank", "format": "json"}}' \\
  "$ARENA_URL/api/data/sql"
```

- `POST /api/data/sql` with `{{"sql": "...", "format": "json"|"csv"}}`, or `GET /api/data/query?q=...`.
- `GET /api/data/schema` lists tables, columns and row counts; `GET /api/data/revision` changes when new results land.
- `GET /data/arena_public.db` downloads the whole database (one SQLite file); `GET /data/<table>.parquet` or
  `.csv` one table (also at `/api/data/export/<name>`). `/data/` lists every file with its size.
- The database is **SQLite**. One `SELECT` (or `WITH ... SELECT`) per request; no `ATTACH`, `PRAGMA` or writes.
  3 s time limit, 50,000 rows, 30 queries per minute per key, one query at a time.

## Who can see what

{VISIBILITY}

## Tables

{render_tables_markdown(schema, docs)}
## Example queries

Replace `'gaul'` with your own team's slug (the one in `/team/<slug>`).

{render_examples_markdown()}
**Timeline of rejected orders**

{REJECTED_ORDERS_RECIPE}
## Build a dashboard with DuckDB

{DUCKDB_RECIPE}
## Tournament of rounds: reveal routes and the full database

{TOURNAMENT_RECIPE}"""


def render_openapi_tag(schema: Sequence[TableSchema], docs: Mapping[str, TableDoc] = TABLE_DOCS) -> str:
    """The short Data & SQL section header in /docs: who sees what, and one line per table."""
    table_lines = "\n".join(f"- `{table.name}`: {docs[table.name].meaning}" for table in schema)
    return (
        "Read-only **SQLite** over finished games. " + VISIBILITY
        + "\n\n" + table_lines
        + "\n\nEvery column with its type, unit and meaning: open `POST /api/data/sql` below, or read `docs/DATA.md`."
    )


def render_openapi_reference(schema: Sequence[TableSchema], docs: Mapping[str, TableDoc] = TABLE_DOCS) -> str:
    """Appended to the SQL and schema endpoints: every table and column, plus example queries."""
    return (
        "\n\n### Tables\n\n" + render_tables_markdown(schema, docs, heading="####")
        + "\n### Example queries\n\nReplace `'gaul'` with your own slug.\n\n" + render_examples_markdown()
    )


def main() -> None:
    schema = current_schema()
    problems = schema_doc_problems(schema)
    if problems:
        raise SystemExit("data docs out of step with the schema:\n  " + "\n  ".join(problems))
    sys.stdout.write(render_data_markdown(schema))


if __name__ == "__main__":
    main()
