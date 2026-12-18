"""What a finished round reveals: every team's pinned bot source, its rejects, and an omniscient view.

Mason's tournament of rounds: during a match fog applies; once the match ends (the review, and
forever after) everything about it is open to every key. The one rule is `is_round_revealed`: round
n is open only when the director says its match has ended (`revealed_through() >= n`). Only the bots
pinned for that round (`<vault>/rounds/<n>/pins.json`) are shown, never a later or unpinned upload.

Pure parts (frozen dataclasses, no disk): pin parsing, the army frames and the fights found in the
sampled snapshots, the per-team stats merge. I/O parts (marked below) read the pins, the bot
directory and the full database read-only.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from arena.bot_file import bot_file_rank, is_bot_file
from arena.history import MILITARY_CLASSES
from web.config import roster_color

REJECT_PREFIX = "order rejected:"
CIVIC_CENTRE = "civic_centre"
PIN_SOURCES = frozenset({"bot", "starter", "idle"})


@dataclass(frozen=True)
class RevealPolicy:
    max_files: int = 40
    max_file_bytes: int = 200_000
    max_total_bytes: int = 1_000_000
    max_rejects_per_team: int = 200
    max_timeline_events: int = 400
    map_frames: int = 24
    fight_cell_m: float = 32.0
    max_fights: int = 60


DEFAULT_POLICY = RevealPolicy()


# ---- the rule --------------------------------------------------------------------------------


def is_round_revealed(round_no: int, revealed_through: int) -> bool:
    """Round n opens only after its match ended. Round 0 or below never exists."""
    return round_no >= 1 and round_no <= revealed_through


def reveal_refusal(round_no: int, revealed_through: int, rounds_total: int | None) -> tuple[int, str] | None:
    """(HTTP status, reason) when round n may not be shown yet, else None."""
    if round_no < 1 or (rounds_total is not None and rounds_total > 0 and round_no > rounds_total):
        return 404, f"there is no round {round_no}"
    if not is_round_revealed(round_no, revealed_through):
        return 409, f"round {round_no} opens when its match ends; bots, rejects and the full view are hidden until then"
    return None


# ---- pins -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class PinRecord:
    """One slot's bot for a round, as the director pinned it."""

    team: str
    sha: str
    path: str
    source: str
    upload_id: str | None = None


def parse_pins(data: Any, round_no: int) -> tuple[PinRecord, ...]:
    """`pins.json` → pins. A file for another round, or malformed rows, give nothing. Pure."""
    if not isinstance(data, Mapping) or data.get("round") != round_no or not isinstance(data.get("pins"), list):
        return ()
    pins = []
    for row in data["pins"]:
        if not isinstance(row, Mapping) or not isinstance(row.get("team"), str) or row.get("source") not in PIN_SOURCES:
            continue
        pins.append(
            PinRecord(
                team=row["team"], sha=str(row.get("sha") or ""), path=str(row.get("path") or ""),
                source=str(row["source"]), upload_id=str(row["upload_id"]) if row.get("upload_id") else None,
            )
        )
    return tuple(pins)


def is_inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


@dataclass(frozen=True)
class SourceFile:
    path: str
    bytes: int
    text: str | None  # None when the file is binary or over the size limit
    note: str = ""


def file_note(size_bytes: int, total_bytes: int, policy: RevealPolicy) -> str:
    """Why a file's text is not shown, or '' to show it. Pure."""
    if size_bytes > policy.max_file_bytes:
        return f"over {policy.max_file_bytes} bytes: not shown"
    if total_bytes + size_bytes > policy.max_total_bytes:
        return f"bot over {policy.max_total_bytes} bytes in total: not shown"
    return ""


def bot_directory(pin: PinRecord, league_root: Path, starter_bot: Path) -> Path | None:
    """Where the pinned bot's files are. Starter: the house bot. Never outside the vault. Pure."""
    if pin.source == "starter":
        return starter_bot.parent
    if pin.source != "bot" or not pin.path:
        return None
    directory = Path(pin.path)
    return directory if is_inside(Path(str(directory.resolve(strict=False))), Path(str(league_root.resolve(strict=False)))) else None


def read_bot_files(pin: PinRecord, league_root: Path, starter_bot: Path, policy: RevealPolicy = DEFAULT_POLICY) -> tuple[SourceFile, ...]:
    """I/O: the pinned bot's files (strategy.py first, or an old upload's general.py). The starter is its single strategy.py."""
    directory = bot_directory(pin, league_root, starter_bot)
    if directory is None or not directory.is_dir():
        return ()
    if pin.source == "starter":
        candidates = [starter_bot] if starter_bot.is_file() else []
    else:
        candidates = sorted(
            (path for path in directory.rglob("*") if path.is_file() and not path.is_symlink() and "__pycache__" not in path.parts),
            key=lambda path: (bot_file_rank(path.relative_to(directory).as_posix()), str(path.relative_to(directory))),
        )
    files: list[SourceFile] = []
    total_bytes = 0
    for path in candidates[: policy.max_files]:
        size_bytes = path.stat().st_size
        relative = path.name if pin.source == "starter" else str(path.relative_to(directory))
        note = file_note(size_bytes, total_bytes, policy)
        text = None
        if not note:
            try:
                text = path.read_text("utf-8")
                total_bytes += size_bytes
            except (UnicodeDecodeError, OSError):
                note = "binary file: not shown"
        files.append(SourceFile(relative, size_bytes, text, note))
    return tuple(files)


# Pins per tournament (B7, Dec 18): `<vault>/rounds/<tournament id>/<n>/pins.json`. The shared
# `<vault>/rounds/<n>/pins.json` is still written (the newest tournament's round n) and read for rounds pinned
# before this change; a file that says another tournament is never read for this one.
TOURNAMENT_DIR = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$")


def shared_pins_file(league_root: Path, round_no: int) -> Path:
    return league_root / "rounds" / str(round_no) / "pins.json"


def tournament_pins_file(league_root: Path, round_no: int, tournament_id: str | None) -> Path | None:
    """`<vault>/rounds/<tournament id>/<n>/pins.json`, or None for no (or an unsafe) tournament id. Pure."""
    if not tournament_id or not TOURNAMENT_DIR.match(tournament_id) or tournament_id.isdigit():
        return None
    return league_root / "rounds" / tournament_id / str(round_no) / "pins.json"


def pins_file(league_root: Path, round_no: int, tournament_id: str | None = None) -> Path:
    """I/O: the pins.json for round n of this tournament: its own when written, else the shared one."""
    own = tournament_pins_file(league_root, round_no, tournament_id)
    return own if own is not None and own.exists() else shared_pins_file(league_root, round_no)


def pins_data(league_root: Path, round_no: int, tournament_id: str | None = None) -> dict[str, Any] | None:
    """I/O: round n's pins.json body for this tournament (None: the newest). A file written for another
    tournament gives None; an old file that names no tournament is taken as it is."""
    try:
        data = json.loads(pins_file(league_root, round_no, tournament_id).read_text("utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if tournament_id and data.get("tournament_id") and data.get("tournament_id") != tournament_id:
        return None
    return data


def read_pins(league_root: Path, round_no: int, tournament_id: str | None = None) -> tuple[PinRecord, ...]:
    """I/O: round n's pins for this tournament (None: the newest); missing, unreadable or another tournament's gives none."""
    data = pins_data(league_root, round_no, tournament_id)
    return parse_pins(data, round_no) if data is not None else ()


def tournament_pin_rounds(league_root: Path, tournament_id: str | None) -> dict[int, dict[str, Any]]:
    """I/O: every round's pins.json body of this tournament: its own files first, then shared ones that name it."""
    found: dict[int, dict[str, Any]] = {}
    own_dir = tournament_pins_file(league_root, 1, tournament_id)
    for root in ([own_dir.parent.parent] if own_dir is not None else []) + [league_root / "rounds"]:
        for path in root.iterdir() if root.is_dir() else ():
            if not path.name.isdigit() or int(path.name) in found:
                continue
            try:
                data = json.loads((path / "pins.json").read_text("utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict) and (not tournament_id or data.get("tournament_id") == tournament_id):
                found[int(path.name)] = data
    return found


# ---- the army map and fights (pure) -------------------------------------------------------------


@dataclass(frozen=True)
class UnitSample:
    id: int
    x: float
    z: float
    is_military: bool


@dataclass(frozen=True)
class TeamSample:
    """One team at one sampled game time (a `snapshots` row: own units and buildings only)."""

    units: tuple[UnitSample, ...]
    centres: tuple[tuple[float, float], ...]
    buildings: int


@dataclass(frozen=True)
class Frame:
    t_game: float
    teams: Mapping[str, TeamSample]


@dataclass(frozen=True)
class Fight:
    """Where units vanished between two samples (killed, or rarely garrisoned): a fight hotspot."""

    x: float
    z: float
    deaths: int
    t_first: float
    t_last: float
    losses_by_team: Mapping[str, int] = field(default_factory=dict)


def is_military_classes(classes: Iterable[str] | None) -> bool:
    return bool(MILITARY_CLASSES.intersection(classes or ()))


def team_sample_from_snapshot(snapshot: Mapping[str, Any]) -> TeamSample:
    """A `snapshots.json` (live/history_rows.snap_rows) → TeamSample. Rows without positions are skipped."""
    units = tuple(
        UnitSample(int(unit["id"]), float(unit["x"]), float(unit["z"]), is_military_classes(unit.get("cls")))
        for unit in snapshot.get("units") or ()
        if isinstance(unit, Mapping) and unit.get("id") is not None and unit.get("x") is not None and unit.get("z") is not None
    )
    buildings = [building for building in snapshot.get("buildings") or () if isinstance(building, Mapping)]
    centres = tuple(
        (float(building["x"]), float(building["z"]))
        for building in buildings
        if building.get("kind") == CIVIC_CENTRE and building.get("x") is not None and building.get("z") is not None
    )
    return TeamSample(units, centres, len(buildings))


def deaths_between(earlier: Frame, later: Frame) -> list[tuple[str, UnitSample]]:
    """Units of each team present in `earlier` and gone in `later`, at their last seen place."""
    gone = []
    for slug, sample in earlier.teams.items():
        if slug not in later.teams:
            continue
        alive = {unit.id for unit in later.teams[slug].units}
        gone.extend((slug, unit) for unit in sample.units if unit.id not in alive)
    return gone


def find_fights(frames: Sequence[Frame], policy: RevealPolicy = DEFAULT_POLICY) -> tuple[Fight, ...]:
    """Deaths binned into map cells, biggest first. Approximate by nature: one sample every few seconds."""
    cells: dict[tuple[int, int], dict[str, Any]] = {}
    for earlier, later in zip(frames, frames[1:]):
        for slug, unit in deaths_between(earlier, later):
            cell = (int(unit.x // policy.fight_cell_m), int(unit.z // policy.fight_cell_m))
            entry = cells.setdefault(cell, {"x": 0.0, "z": 0.0, "deaths": 0, "t_first": later.t_game, "t_last": later.t_game, "losses": {}})
            entry["x"] += unit.x
            entry["z"] += unit.z
            entry["deaths"] += 1
            entry["t_first"] = min(entry["t_first"], later.t_game)
            entry["t_last"] = max(entry["t_last"], later.t_game)
            entry["losses"][slug] = entry["losses"].get(slug, 0) + 1
    fights = [
        Fight(round(entry["x"] / entry["deaths"], 1), round(entry["z"] / entry["deaths"], 1), entry["deaths"],
              entry["t_first"], entry["t_last"], dict(sorted(entry["losses"].items())))
        for entry in cells.values()
    ]
    return tuple(sorted(fights, key=lambda fight: (-fight.deaths, fight.t_first))[: policy.max_fights])


def pick_frames(frames: Sequence[Frame], count: int) -> tuple[Frame, ...]:
    """Up to `count` frames evenly spread from the first to the last. Pure."""
    if count <= 0 or not frames:
        return ()
    if len(frames) <= count:
        return tuple(frames)
    if count == 1:
        return (frames[-1],)
    step = (len(frames) - 1) / (count - 1)
    return tuple(frames[round(index * step)] for index in range(count))


def frame_to_json(frame: Frame) -> dict[str, Any]:
    """Compact: army positions as [x, z] pairs, worker count, civic centres."""
    return {
        "t": frame.t_game,
        "teams": {
            slug: {
                "army": [[round(unit.x), round(unit.z)] for unit in sample.units if unit.is_military],
                "workers": sum(1 for unit in sample.units if not unit.is_military),
                "centres": [[round(x), round(z)] for x, z in sample.centres],
                "buildings": sample.buildings,
            }
            for slug, sample in sorted(frame.teams.items())
        },
    }


def map_extent(frames: Sequence[Frame], declared_size: float | None) -> float:
    """The map's width in metres: the declared size, else just past the furthest thing seen."""
    if declared_size:
        return float(declared_size)
    furthest = max(
        (max(unit.x, unit.z) for frame in frames for sample in frame.teams.values() for unit in sample.units),
        default=0.0,
    )
    return float(max(256.0, round(furthest * 1.05)))


# ---- per-team stats (pure) -------------------------------------------------------------------------

HISTORY_FIELDS = ("kills", "losses", "food", "wood", "stone", "metal", "pop_peak", "army_peak", "buildings_peak")
RESULT_FIELDS = (
    "placement", "result", "score", "points", "eliminated_t", "ended_by", "bot_sha256",
    "units_killed", "units_lost", "buildings_destroyed", "buildings_lost", "units_trained", "buildings_built",
    "food_gathered", "wood_gathered", "stone_gathered", "metal_gathered",
    "food_spent", "wood_spent", "stone_spent", "metal_spent", "peak_population",
    "infantry_killed", "civilians_killed", "civic_centres_destroyed",
)


def merge_team_stats(
    slots: Sequence[Mapping[str, Any]],
    history_rows: Mapping[str, Mapping[str, Any]],
    result_rows: Mapping[str, Mapping[str, Any]],
    people: Mapping[int, Mapping[str, Any]],
    version_of_sha: Mapping[tuple[int, str], int],
) -> list[dict[str, Any]]:
    """One entry per slot that played: identity, team of people, the engine's stats and our own counts.

    The upload hash is replaced by the team's version number (the source is on the bots route).
    """
    teams = []
    for slot in slots:
        slug = str(slot["slug"])
        result = dict(result_rows.get(slug) or {})
        history = history_rows.get(slug) or {}
        team_id = result.get("workshop_team_id", slot.get("workshop_team_id"))
        sha = result.pop("bot_sha256", None)
        version_no = version_of_sha.get((int(team_id), sha), 0) if team_id is not None and sha else 0
        entry: dict[str, Any] = {
            "slot": slug, "nation": slot.get("name"), "civ": slot.get("civ"), "color": slot.get("color"),
            "player": slot.get("player_id"),
            "team": dict(people[int(team_id)]) if team_id is not None and int(team_id) in people else None,
            "version_no": version_no,
        }
        entry.update({name: result.get(name) for name in RESULT_FIELDS if name != "bot_sha256"})
        entry.update({name: history.get(name) for name in HISTORY_FIELDS})
        # One name for civic centres (finding #17): the engine's count, else the history row's.
        if entry.get("civic_centres_destroyed") is None:
            entry["civic_centres_destroyed"] = history.get("cc_destroyed")
        entry["civic_centres_lost"] = history.get("cc_lost")
        entry["round_won"] = None if entry.get("result") is None else int(entry["result"] == "win")
        teams.append(entry)
    return sorted(teams, key=lambda team: (team["placement"] is None, team["placement"] or 0, team["slot"]))


# ---- I/O: the full database, read-only ---------------------------------------------------------------


def open_read_only(db_path: str | Path) -> sqlite3.Connection | None:
    path = Path(db_path)
    if not path.is_file():
        return None
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5.0)
    connection.row_factory = sqlite3.Row
    return connection


def has_columns(connection: sqlite3.Connection, table: str) -> set[str]:
    return {str(info[1]) for info in connection.execute(f"PRAGMA table_info({table})")}


def round_match(connection: sqlite3.Connection, round_no: int, tournament_id: str | None) -> dict[str, Any] | None:
    """Round n's main match: the newest ended `live` match of that round (of the tournament, if known)."""
    sql = (
        "SELECT id, status, map, size, seed, speed, started_at, ended_at, winner_team, round, duration_s, kind, "
        "tournament_id, ended_by, measured_speed FROM matches WHERE round = ? AND kind = 'live' AND status = 'ended'"
    )
    parameters: list[Any] = [round_no]
    if tournament_id:
        rows = connection.execute(sql + " AND tournament_id = ? ORDER BY ended_at DESC, id DESC LIMIT 1", [*parameters, tournament_id]).fetchall()
        if rows:
            return dict(rows[0])
    row = connection.execute(sql + " ORDER BY ended_at DESC, id DESC LIMIT 1", parameters).fetchone()
    return dict(row) if row else None


def load_people(connection: sqlite3.Connection) -> dict[int, dict[str, Any]]:
    from arena import team_records as tr

    return {team_id: {"id": team.id, "name": team.name, "members": list(team.members)} for team_id, team in tr.load_teams(connection).items()}


def load_frames(connection: sqlite3.Connection, match_id: str) -> tuple[Frame, ...]:
    slug_by_team_id = {int(row["id"]): str(row["slug"]) for row in connection.execute("SELECT id, slug FROM teams WHERE match_id = ?", (match_id,))}
    by_time: dict[float, dict[str, TeamSample]] = {}
    for row in connection.execute(
        "SELECT t_game, team_id, json FROM snapshots WHERE match_id = ? AND team_id IS NOT NULL ORDER BY t_game", (match_id,)
    ):
        slug = slug_by_team_id.get(int(row["team_id"]))
        if slug is None:
            continue
        try:
            snapshot = json.loads(row["json"])
        except (TypeError, json.JSONDecodeError):
            continue
        if isinstance(snapshot, Mapping):
            by_time.setdefault(float(row["t_game"]), {})[slug] = team_sample_from_snapshot(snapshot)
    return tuple(Frame(t_game, teams) for t_game, teams in sorted(by_time.items()))


def load_rejects(connection: sqlite3.Connection, match_id: str, policy: RevealPolicy = DEFAULT_POLICY) -> dict[str, dict[str, Any]]:
    """Every team's rejected orders in that match (events of kind `bot`, text `order rejected:`)."""
    out: dict[str, dict[str, Any]] = {}
    for row in connection.execute(
        "SELECT team, t_game, text FROM events WHERE match = ? AND kind = 'bot' AND team IS NOT NULL ORDER BY t_game, id", (match_id,)
    ):
        if not str(row["text"]).lower().startswith(REJECT_PREFIX):
            continue
        entry = out.setdefault(str(row["team"]), {"count": 0, "rejects": []})
        entry["count"] += 1
        if len(entry["rejects"]) < policy.max_rejects_per_team:
            entry["rejects"].append({"t": float(row["t_game"]), "text": str(row["text"])})
    return out


def load_round_view(connection: sqlite3.Connection, match: Mapping[str, Any], policy: RevealPolicy = DEFAULT_POLICY) -> dict[str, Any]:
    """The omniscient post-match view of one ended match."""
    from arena import team_records as tr

    match_id = str(match["id"])
    slot_columns = has_columns(connection, "teams")
    team_column = ", workshop_team_id" if "workshop_team_id" in slot_columns else ""
    slots = [dict(row) for row in connection.execute(f"SELECT slug, name, color, civ, player_id{team_column} FROM teams WHERE match_id = ? ORDER BY player_id", (match_id,))]
    for slot in slots:  # today's roster colour, not the one the runner had when this match was played
        slot["color"] = roster_color(slot["slug"], slot.get("color"))
    history_rows = {str(row["slug"]): dict(row) for row in connection.execute("SELECT * FROM history_results WHERE match_id = ?", (match_id,))}
    result_rows: dict[str, dict[str, Any]] = {}
    all_rows = tr.load_result_rows(connection)
    for row in all_rows:
        if row.match_id == match_id:
            result_rows[row.slot] = asdict(row)
    numbers = tr.version_numbers(all_rows)
    teams = merge_team_stats(slots, history_rows, result_rows, load_people(connection), numbers)
    timeline_rows = connection.execute(
        "SELECT t_game, team, kind, text FROM history_events WHERE match_id = ? ORDER BY t_game, id LIMIT ?", (match_id, policy.max_timeline_events)
    ).fetchall()
    series: dict[str, list[list[float]]] = {}
    for row in connection.execute(
        "SELECT slug, t_game, pop, army, kills, losses, food + wood + stone + metal AS stock FROM history_series WHERE match_id = ? ORDER BY t_game", (match_id,)
    ):
        series.setdefault(str(row["slug"]), []).append([row["t_game"], row["pop"], row["army"], row["kills"], row["losses"], row["stock"]])
    frames = load_frames(connection, match_id)
    return {
        "match": {key: match.get(key) for key in ("id", "map", "size", "seed", "started_at", "ended_at", "duration_s", "ended_by", "measured_speed", "tournament_id", "round")}
        | {"winner": match.get("winner_team")},
        "teams": teams,
        "timeline": [{"t": row["t_game"], "team": row["team"], "kind": row["kind"], "text": row["text"]} for row in timeline_rows],
        "series_columns": ["t", "pop", "army", "kills", "losses", "stock"],
        "series": series,
        "map": {
            "size": map_extent(frames, match.get("size")),
            "frames": [frame_to_json(frame) for frame in pick_frames(frames, policy.map_frames)],
            "fights": [asdict(fight) for fight in find_fights(frames, policy)],
            "samples": len(frames),
            "replay": f"/api/rounds/{match.get('round')}/replay" if match.get("round") else None,
        },
        "rejects": load_rejects(connection, match_id, policy),
        "replay": f"/api/replays/{match_id}.zip",
    }


def round_people(connection: sqlite3.Connection | None, match: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    """slot -> the team of people that played it in that match (for the bots listing)."""
    if connection is None or match is None:
        return {}
    people = load_people(connection)
    out = {}
    columns = has_columns(connection, "teams")
    if "workshop_team_id" not in columns:
        return {}
    for row in connection.execute("SELECT slug, workshop_team_id FROM teams WHERE match_id = ?", (match["id"],)):
        if row["workshop_team_id"] is not None and int(row["workshop_team_id"]) in people:
            out[str(row["slug"])] = people[int(row["workshop_team_id"])]
    return out


def bots_json(
    round_no: int,
    pins: Sequence[PinRecord],
    files_by_slot: Mapping[str, Sequence[SourceFile]],
    people_by_slot: Mapping[str, Mapping[str, Any]],
    nations: Mapping[str, Mapping[str, Any]],
    match_id: str | None,
    uploader_of: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """GET /api/rounds/<n>/bots. Pure. `uploader_of` maps an upload id to the name of who sent it."""
    uploader_of = uploader_of or {}
    bots = []
    for pin in pins:
        files = list(files_by_slot.get(pin.team, ()))
        strategy = next((source_file.text for source_file in sorted(files, key=lambda f: bot_file_rank(f.path)) if is_bot_file(source_file.path)), None)
        nation = nations.get(pin.team) or {}
        bots.append(
            {
                "slot": pin.team,
                "nation": nation.get("name"),
                "civ": nation.get("civ"),
                "color": nation.get("color"),
                "team": dict(people_by_slot[pin.team]) if pin.team in people_by_slot else None,
                "source": pin.source,
                "sha": pin.sha or None,
                "upload_id": pin.upload_id,
                "uploaded_by": uploader_of.get(pin.upload_id or "") or None,
                "strategy_py": strategy,
                "general_py": strategy,  # the old field name: JSON fields are a public contract
                "files": [asdict(source_file) for source_file in files],
            }
        )
    return {"round": round_no, "match_id": match_id, "bots": bots}
