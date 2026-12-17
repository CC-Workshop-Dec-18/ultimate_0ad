"""Pure decisions in ops/camera: engine watchdog restarts and camera target choice."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

CAMERA_DIR = Path(__file__).resolve().parent.parent / "ops" / "camera"


def load_module(name: str):
    module_name = f"ops_camera_{name}"  # not "watchdog": that is also a PyPI package
    spec = importlib.util.spec_from_file_location(module_name, CAMERA_DIR / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module  # dataclasses look the module up
    spec.loader.exec_module(module)
    return module


watchdog = load_module("watchdog")
cam_writer = load_module("cam_writer")


# ---- watchdog ----------------------------------------------------------------


def test_revives_once_when_interface_goes_down_then_reports_recovery():
    state = watchdog.WatchdogState()
    state, decision = watchdog.next_watchdog_state(state, is_rl_listening=True, now_s=100.0)
    assert decision == watchdog.WatchdogDecision()

    state, decision = watchdog.next_watchdog_state(state, is_rl_listening=False, now_s=110.0)
    assert decision.should_revive and state.down_since_s == 110.0

    state, decision = watchdog.next_watchdog_state(state, is_rl_listening=False, now_s=120.0)
    assert not decision.should_revive and state.down_since_s == 110.0

    state, decision = watchdog.next_watchdog_state(state, is_rl_listening=True, now_s=135.5)
    assert decision.recovered_after_s == 25.5 and state.down_since_s is None


def test_engine_command_and_install_root():
    binary = Path("/opt/0ad/squashfs-root/usr/bin/pyrogenesis")
    policy = watchdog.WatchdogPolicy(rl_port=6030)
    command = watchdog.engine_command(binary, policy)
    assert command[:2] == [str(binary), "-rl-interface=127.0.0.1:6030"]
    assert "-mod=user" in command and "-conf=windowed:true" in command
    assert watchdog.install_root_of(binary) == Path("/opt/0ad/squashfs-root")


def test_resolve_pyrogenesis_falls_back_to_default(tmp_path):
    default = tmp_path / "pyrogenesis"
    assert watchdog.resolve_pyrogenesis("", None, default) == default.resolve()
    assert watchdog.resolve_pyrogenesis("pyrogenesis", None, default) == default.resolve()
    found = tmp_path / "bin" / "pyro"
    assert watchdog.resolve_pyrogenesis("pyro", str(found), default) == found.resolve()


def test_find_window_address():
    clients = [{"class": "kitty", "address": "0x1"}, {"class": "pyrogenesis", "address": "0x2"}]
    assert watchdog.find_window_address(clients, "pyrogenesis") == "0x2"
    assert watchdog.find_window_address(clients, "firefox") is None


# ---- camera writer -----------------------------------------------------------


def snapshot(first: list[tuple[str, float, float]], second: list[tuple[str, float, float]]) -> dict:
    def units(rows):
        return {"units": [{"c": unit_class, "x": x, "z": z} for unit_class, x, z in rows]}

    return {"factions": {"1": units(first), "2": units(second)}}


def test_close_armies_are_a_clash_at_the_midpoint():
    target = cam_writer.choose_camera_target(
        snapshot([("infantry", 100, 100)], [("cavalry", 200, 100)])
    )
    assert (target.kind, target.x, target.z, target.distance) == ("clash", 150, 100, 100)


def test_far_armies_march_from_the_farther_base():
    target = cam_writer.choose_camera_target(snapshot(
        [("infantry", 900, 900), ("civil_centre", 0, 0)],
        [("infantry", 0, 1800), ("civil_centre", 0, 1700)],
    ))
    assert target.kind == "march-sparta"


def test_army_near_enemy_civilians_is_a_raid():
    target = cam_writer.choose_camera_target(snapshot([("infantry", 0, 0)], [("female", 50, 0)]))
    assert target.kind == "raid"


def test_only_a_base_and_empty_map():
    assert cam_writer.choose_camera_target(snapshot([], [("civil_centre", 5, 6)])).kind == "base-gaul"
    assert cam_writer.choose_camera_target({"factions": {}}) is None


def test_writer_writes_on_cell_change_and_clears_once_per_match_end():
    policy = cam_writer.CameraPolicy()
    target = cam_writer.CameraTarget(400.0, 500.0, "clash", 10.0)
    step = cam_writer.next_writer_step(cam_writer.WriterState(), target, False, 1000.0, policy)
    assert step.payload == {"x": 400.0, "z": 350.0, "kind": "clash", "t": 1000}

    nudged = cam_writer.CameraTarget(405.0, 502.0, "clash", 10.0)
    assert cam_writer.next_writer_step(step.state, nudged, False, 1001.0, policy).payload is None

    ended = cam_writer.next_writer_step(step.state, None, True, 1002.0, policy)
    assert ended.should_clear_target and ended.should_announce_end
    again = cam_writer.next_writer_step(ended.state, None, True, 1003.0, policy)
    assert not again.should_clear_target and not again.should_announce_end

    assert cam_writer.next_writer_step(again.state, target, False, 1004.0, policy).payload is not None


def test_match_over_from_health():
    assert cam_writer.is_match_over({"match": {"ended": True}})
    assert cam_writer.is_match_over({"victor": "gaul"})
    assert not cam_writer.is_match_over({"match": {"ended": False}})
