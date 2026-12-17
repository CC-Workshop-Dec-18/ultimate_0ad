# Native 0 A.D. camera follow (no mouse)

The live engine camera follows the fight entirely inside the game — it never
touches the mouse, keyboard, focus, or workspace you are on.

## How it works

1. **`z_arena_camera.js`** — session script in the `user` mod. At match start
   it centers + pulls back, then polls `gui/session/arena_cam_target.json`
   (via `Engine.ReadJSONFile`, `VFS_MOUNT_WATCH`) and pans with
   `Engine.CameraMoveTo(x, z)` whenever the fight moves. It also writes
   `arena_cam_state.json` (what it actually applied) for outside verification.
2. **`cam_writer.py`** — reads the runner (`:8000/api/state`), picks the most
   interesting point (clash / raid / march / army / base), and writes the
   target JSON. Runs across matches (idles while a match is ended).
   The choice is `choose_camera_target()` and the write decision is `next_writer_step()`,
   both pure with a `CameraPolicy` (clash radius, south offset, cell size).
3. **`watchdog.py`** — keeps the RL engine (`:6000`) alive: if it goes dark,
   relaunches pyrogenesis with the live flags, waits for the interface,
   tells the runner (`:8200`) to restart, and re-fullscreens the window.
   The decision is `next_watchdog_state()` (pure, `WatchdogPolicy`); sockets and subprocesses stay in `main`.

## Install / run

```bash
# 1. install the session script into the user mod
cp ops/camera/z_arena_camera.js ~/.local/share/0ad/mods/user/gui/session/
# (takes effect on the next match reset; the mod is mounted with VFS_MOUNT_WATCH)

# 2. camera target writer (persistent across matches). Needs the runner's spectator key
#    in the environment; it is never committed. ARENA_CAM_STATE_BASE defaults to http://127.0.0.1:8000.
mkdir -p ~/.cache/arena-ops
ARENA_SPECTATOR_KEY=<spectator key> setsid python3 ops/camera/cam_writer.py > ~/.cache/arena-ops/cam_writer.log 2>&1 &

# 3. engine watchdog (engine from PYROGENESIS, default ~/.local/opt/0ad-r28)
setsid python3 ops/camera/watchdog.py > ~/.cache/arena-ops/watchdog.log 2>&1 &
```

Verify: `cat ~/.local/share/0ad/mods/user/gui/session/arena_cam_state.json`
should show `applied` tracking the live `target`.

This replaces the old XTest scripts (`arena_cam_follow.py` et al. in `/tmp`),
which moved the real cursor and clicked to pan — stealing the operator's
mouse and forcing workspace switches.
