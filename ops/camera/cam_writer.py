#!/usr/bin/env python3
"""Write the live fight target for the native 0 A.D. camera session script.

Reads the runner's /api/state, picks the most interesting point (clash / raid
/ march / army / base) and writes it to the user mod so the in-engine session
script (gui/session/z_arena_camera.js) pans the camera there with
Engine.CameraMoveTo — no mouse, no focus stealing, no workspace switch.

Where to point the camera is decided by pure functions over frozen dataclasses
(`choose_camera_target`, `next_writer_step`); HTTP, the target file and the
clock stay in `main`.

Env: ARENA_SPECTATOR_KEY (required; the runner's spectator key, never committed),
ARENA_CAM_STATE_BASE (default http://127.0.0.1:8000).

Replaces the XTest-based cam_follow.py (which moved the cursor and clicked).
"""
from __future__ import annotations

import json
import math
import os
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

TARGET_FILE = Path.home() / ".local/share/0ad/mods/user/gui/session/arena_cam_target.json"

MILITARY_CLASSES = ("infantry", "cavalry")
CIVILIAN_CLASSES = ("female",)
CIVIC_CENTRE_CLASSES = ("civil_centre",)


@dataclass(frozen=True)
class CameraPolicy:
    clash_radius: float = 220.0
    # +Z is north. Nudge the look-at point south so the fight sits in the upper frame.
    south_offset: float = 150.0
    # The target is rewritten only when it moves to another cell of this size (or changes kind).
    target_cell_size: float = 20.0
    poll_every_s: float = 0.7
    idle_after_match_s: float = 2.0
    # Labels used in `kind` for player 1 and player 2.
    first_player_label: str = "sparta"
    second_player_label: str = "gaul"


@dataclass(frozen=True)
class Unit:
    x: float
    z: float


@dataclass(frozen=True)
class CameraTarget:
    x: float
    z: float
    kind: str
    distance: float


@dataclass(frozen=True)
class WriterState:
    """The cell last written, or the marker "ended" while the match is over."""

    last_written: tuple | str | None = None


@dataclass(frozen=True)
class WriterStep:
    state: WriterState
    should_clear_target: bool = False
    should_announce_end: bool = False
    payload: dict | None = None


def units_of_player(game_state: dict, player: int, classes: tuple[str, ...]) -> list[Unit]:
    faction = (game_state.get("factions") or {}).get(str(player)) or {}
    return [
        Unit(float(unit["x"]), float(unit["z"]))
        for unit in faction.get("units") or []
        if unit.get("c") in classes and unit.get("x") is not None and unit.get("z") is not None
    ]


def centroid(units: list[Unit]) -> tuple[float, float]:
    return (sum(unit.x for unit in units) / len(units), sum(unit.z for unit in units) / len(units))


def closest_pair(first: list[Unit], second: list[Unit]) -> tuple[float, Unit, Unit] | None:
    best = None
    for first_unit in first:
        for second_unit in second:
            distance = math.hypot(first_unit.x - second_unit.x, first_unit.z - second_unit.z)
            if best is None or distance < best[0]:
                best = (distance, first_unit, second_unit)
    return best


def midpoint_target(pair: tuple[float, Unit, Unit], kind: str) -> CameraTarget:
    distance, first_unit, second_unit = pair
    return CameraTarget((first_unit.x + second_unit.x) / 2, (first_unit.z + second_unit.z) / 2, kind, distance)


def choose_camera_target(game_state: dict, policy: CameraPolicy = CameraPolicy()) -> CameraTarget | None:
    """Clash > raid > march > army > base, for a two-player spectator snapshot."""
    first_label, second_label = policy.first_player_label, policy.second_player_label
    first_military = units_of_player(game_state, 1, MILITARY_CLASSES)
    second_military = units_of_player(game_state, 2, MILITARY_CLASSES)
    first_civilians = units_of_player(game_state, 1, CIVILIAN_CLASSES)
    second_civilians = units_of_player(game_state, 2, CIVILIAN_CLASSES)
    first_centres = units_of_player(game_state, 1, CIVIC_CENTRE_CLASSES)
    second_centres = units_of_player(game_state, 2, CIVIC_CENTRE_CLASSES)
    first_anything = first_military or first_civilians or first_centres
    second_anything = second_military or second_civilians or second_centres

    if first_military and second_military:
        clash = closest_pair(first_military, second_military)
        if clash and clash[0] <= policy.clash_radius:
            return midpoint_target(clash, "clash")
        raid = closest_pair(first_military, second_civilians or second_centres or second_anything)
        counter_raid = closest_pair(second_military, first_civilians or first_centres or first_anything)
        if raid is None or (counter_raid and counter_raid[0] < raid[0]):
            raid = counter_raid
        if raid and raid[0] <= policy.clash_radius:
            return midpoint_target(raid, "raid")
        first_army, second_army = centroid(first_military), centroid(second_military)
        first_march = (
            math.hypot(first_army[0] - first_centres[0].x, first_army[1] - first_centres[0].z) if first_centres else 0
        )
        second_march = (
            math.hypot(second_army[0] - second_centres[0].x, second_army[1] - second_centres[0].z)
            if second_centres else 0
        )
        if first_march >= second_march:
            return CameraTarget(first_army[0], first_army[1], f"march-{first_label}", first_march)
        return CameraTarget(second_army[0], second_army[1], f"march-{second_label}", second_march)

    for attackers, victims, label in (
        (second_military, first_civilians or first_centres, second_label),
        (first_military, second_civilians or second_centres, first_label),
    ):
        if attackers and victims:
            pair = closest_pair(attackers, victims)
            if pair:
                if pair[0] <= policy.clash_radius:
                    return midpoint_target(pair, "raid")
                return CameraTarget(pair[1].x, pair[1].z, f"march-{label}", pair[0])

    if first_military:
        x, z = centroid(first_military)
        return CameraTarget(x, z, f"army-{first_label}", 0)
    if second_military:
        x, z = centroid(second_military)
        return CameraTarget(x, z, f"army-{second_label}", 0)
    if first_centres:
        return CameraTarget(first_centres[0].x, first_centres[0].z, f"base-{first_label}", 0)
    if second_centres:
        return CameraTarget(second_centres[0].x, second_centres[0].z, f"base-{second_label}", 0)
    return None


def is_match_over(health: dict) -> bool:
    return bool((health.get("match") or {}).get("ended") or health.get("victor"))


def target_cell(target: CameraTarget, policy: CameraPolicy) -> tuple[int, int, str]:
    return (
        round(target.x / policy.target_cell_size),
        round(target.z / policy.target_cell_size),
        target.kind.split("-")[0],
    )


def camera_file_payload(target: CameraTarget, policy: CameraPolicy, now_s: float) -> dict:
    """JSON read by z_arena_camera.js (x, z, kind; t is wall seconds)."""
    return {
        "x": round(target.x, 1),
        "z": round(target.z - policy.south_offset, 1),
        "kind": target.kind,
        "t": int(now_s),
    }


def next_writer_step(
    previous: WriterState,
    target: CameraTarget | None,
    is_over: bool,
    now_s: float,
    policy: CameraPolicy = CameraPolicy(),
) -> WriterStep:
    """Clear the target once per match end; otherwise write only when the target cell changes."""
    if is_over:
        if previous.last_written == "ended":
            return WriterStep(previous)
        return WriterStep(WriterState("ended"), should_clear_target=True, should_announce_end=True)
    if target is None:
        return WriterStep(previous)
    cell = target_cell(target, policy)
    if cell == previous.last_written:
        return WriterStep(previous)
    return WriterStep(WriterState(cell), payload=camera_file_payload(target, policy, now_s))


# ---- edges -----------------------------------------------------------------


def fetch_json(url: str):
    with urllib.request.urlopen(url, timeout=3) as response:
        return json.loads(response.read())


def main(policy: CameraPolicy = CameraPolicy()) -> None:
    spectator_key = os.environ.get("ARENA_SPECTATOR_KEY", "").strip()
    if not spectator_key:
        raise SystemExit("cam_writer: set ARENA_SPECTATOR_KEY (the runner's spectator key).")
    state_base = os.environ.get("ARENA_CAM_STATE_BASE", "http://127.0.0.1:8000").rstrip("/")
    state_url = f"{state_base}/api/state?key={urllib.parse.quote(spectator_key)}"
    health_url = f"{state_base}/api/health"

    TARGET_FILE.parent.mkdir(parents=True, exist_ok=True)
    writer = WriterState()
    while True:
        try:
            is_over = is_match_over(fetch_json(health_url))
            target = None if is_over else choose_camera_target(fetch_json(state_url), policy)
            step = next_writer_step(writer, target, is_over, time.time(), policy)
            writer = step.state
            if step.should_announce_end:
                print("match over; idling for next match", flush=True)
            if step.should_clear_target:
                # Drop the stale target so the engine recentres on the new match.
                try:
                    TARGET_FILE.unlink(missing_ok=True)
                except OSError:
                    pass
            if step.payload is not None and target is not None:
                TARGET_FILE.write_text(json.dumps(step.payload))
                print("target", target.kind, round(target.x, 1), round(target.z, 1),
                      "d", round(target.distance, 1), flush=True)
            if is_over:
                time.sleep(policy.idle_after_match_s)
                continue
        except Exception as error:  # noqa: BLE001
            print("err", error, flush=True)
        time.sleep(policy.poll_every_s)


if __name__ == "__main__":
    main()
