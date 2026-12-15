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
3. **`watchdog.py`** — keeps the RL engine (`:6000`) alive: if it goes dark,
   relaunches pyrogenesis with the live flags, waits for the interface,
   tells the runner (`:8200`) to restart, and re-fullscreens the window.

## Install / run

```bash
# 1. install the session script into the user mod
cp ops/camera/z_arena_camera.js ~/.local/share/0ad/mods/user/gui/session/
# (takes effect on the next match reset; the mod is mounted with VFS_MOUNT_WATCH)

# 2. camera target writer (persistent across matches)
setsid python3 ops/camera/cam_writer.py > /tmp/arena_cam_follow_file.log 2>&1 &

# 3. engine watchdog
setsid python3 ops/camera/watchdog.py > /tmp/arena_watchdog.log 2>&1 &
```

Verify: `cat ~/.local/share/0ad/mods/user/gui/session/arena_cam_state.json`
should show `applied` tracking the live `target`.

This replaces the old XTest scripts (`arena_cam_follow.py` et al. in `/tmp`),
which moved the real cursor and clicked to pan — stealing the operator's
mouse and forcing workspace switches.
