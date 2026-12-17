/**
 * Arena camera: center + pull back at match start, then follow the live
 * fight target written by the runner to gui/session/arena_cam_target.json.
 *
 * Pure engine-side (Engine.CameraMoveTo / SetCameraData) — never touches the
 * mouse or keyboard, so it cannot steal clicks or move the cursor, and it
 * needs no window focus or workspace switch.
 *
 * Loaded after session.js (z_ prefix) via the gui/session/ script directory
 * of the "user" mod (mounted with VFS_MOUNT_WATCH, so the target file is
 * re-read as the runner rewrites it).
 */
(function () {
	if (typeof onTick !== "function")
		return;

	const orig = onTick;
	const TARGET = "gui/session/arena_cam_target.json";
	const DEBUG = "gui/session/arena_cam_state.json";

	let frames = 0;
	let lastX = -1e9;
	let lastZ = -1e9;
	let appliedKind = "";

	function initialFrame() {
		let tiles = 512;
		if (typeof g_GameAttributes !== "undefined" && g_GameAttributes && g_GameAttributes.settings && g_GameAttributes.settings.Size)
			tiles = g_GameAttributes.settings.Size;
		const world = tiles * 4;
		const cx = world / 2;
		const cz = world / 2;
		if (typeof Engine.CameraMoveTo === "function")
			Engine.CameraMoveTo(cx, cz);
		if (typeof Engine.SetCameraData === "function")
			Engine.SetCameraData(cx, world * 0.55, cz, 0.95, 0, Math.max(180, world * 0.42));
	}

	function readTarget() {
		if (typeof Engine.ReadJSONFile !== "function")
			return null;
		try {
			const t = Engine.ReadJSONFile(TARGET);
			if (!t || typeof t.x !== "number" || typeof t.z !== "number")
				return null;
			return t;
		} catch (e) {
			return null;
		}
	}

	onTick = function () {
		orig();
		frames++;

		// Center + pull back for the first ~2 s, then hand over to follow mode.
		if (frames <= 90) {
			try { initialFrame(); } catch (e) {}
			return;
		}

		// Poll the target file every 30 frames (~0.5 s).
		if (frames % 30 !== 0)
			return;

		const t = readTarget();
		if (!t)
			return;

		const dx = Math.abs(t.x - lastX);
		const dz = Math.abs(t.z - lastZ);
		if (dx >= 24 || dz >= 24) {
			try {
				if (typeof Engine.CameraMoveTo === "function")
					Engine.CameraMoveTo(t.x, t.z);
				lastX = t.x;
				lastZ = t.z;
				appliedKind = t.kind || "";
			} catch (e) {}
		}

		// Occasional debug write (readable from outside 0 A.D. for verification).
		if (frames % 300 === 0) {
			try {
				if (typeof Engine.WriteJSONFile === "function")
					Engine.WriteJSONFile(DEBUG, {
						frame: frames,
						target: t,
						applied: { x: lastX, z: lastZ, kind: appliedKind }
					});
			} catch (e) {}
		}
	};
})();
