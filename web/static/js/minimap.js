/* 2.5D map. Engine (x,z) via fittedIso — never follows units (no drift). */
(function (g) {
  function visionR(kind, cls) {
    const role = g.roleOf(kind, cls);
    if (role === "civic") return 92;
    if (role === "cavalry") return 86;
    if (role === "civilian") return 34;
    if (role === "building") return 40;
    return 78;
  }

  g.roleOf = function roleOf(kind, cls) {
    const k = (kind || "").toLowerCase();
    const c = (cls || []).map((x) => String(x).toLowerCase());
    if (k === "civic_centre" || c.includes("civic")) return "civic";
    if (k === "barracks") return "barracks";
    if (k === "farmstead") return "farmstead";
    if (["house", "storehouse", "wall", "tower", "fortress", "temple"].includes(k) || c.includes("building"))
      return "building";
    if (c.includes("worker") || ["citizen", "female_citizen", "female"].includes(k)) return "civilian";
    if (c.includes("cavalry") || k.startsWith("cavalry")) return "cavalry";
    if (c.includes("siege") || k.includes("siege")) return "siege";
    if (c.includes("ship") || k.includes("ship") || k.includes("boat")) return "ship";
    if (k === "tree" || k === "wood") return "tree";
    if (k === "rock") return "rock";
    if (k === "food" || k === "berry") return "food";
    if (k === "stone") return "stone";
    if (k === "metal" || k === "ore") return "metal";
    return "infantry";
  };

  function scoreColor(snap, player) {
    const rows = snap.scoreboard || (snap.teams || []).map((t) => t);
    const row = rows.find((r) => Number(r.player) === Number(player));
    return row && row.color ? row.color : "#888";
  }

  function liveDt(snap) {
    if (!snap || snap._at == null) return 0;
    return Math.min(0.7, Math.max(0, (performance.now() - snap._at) / 1000));
  }

  function liveXZ(ent, dt) {
    return [Number(ent.x) + (Number(ent.vx) || 0) * dt, Number(ent.z) + (Number(ent.vz) || 0) * dt];
  }

  function spriteH(fit, role) {
    const s = Math.max(0.4, fit.scale);
    if (role === "civic") return Math.max(40, Math.min(80, s * 36));
    if (role === "building" || role === "barracks" || role === "farmstead") return Math.max(28, Math.min(56, s * 24));
    if (role === "tree") return Math.max(22, Math.min(44, s * 18));
    if (role === "cavalry") return Math.max(22, Math.min(38, s * 15));
    if (role === "civilian") return Math.max(16, Math.min(28, s * 12));
    if (role === "food" || role === "stone" || role === "metal" || role === "rock") return Math.max(16, Math.min(28, s * 12));
    return Math.max(20, Math.min(36, s * 14));
  }

  function drawGround(cx, fit, size) {
    const c0 = g.screenXY(fit, 0, 0);
    const c1 = g.screenXY(fit, size, 0);
    const c2 = g.screenXY(fit, size, size);
    const c3 = g.screenXY(fit, 0, size);
    const grass = cx.createLinearGradient(c3[0], c2[1], c1[0], c0[1]);
    grass.addColorStop(0, "#3A5A34");
    grass.addColorStop(0.5, "#4A6B3C");
    grass.addColorStop(1, "#2E4A2C");
    cx.beginPath();
    cx.moveTo(c0[0], c0[1]);
    cx.lineTo(c1[0], c1[1]);
    cx.lineTo(c2[0], c2[1]);
    cx.lineTo(c3[0], c3[1]);
    cx.closePath();
    cx.fillStyle = grass;
    cx.fill();
    cx.strokeStyle = "rgba(20,28,18,0.55)";
    cx.lineWidth = 1.4;
    cx.stroke();
    cx.save();
    cx.clip();
    const step = size >= 200 ? 32 : 16;
    cx.strokeStyle = "rgba(255,255,255,0.06)";
    cx.lineWidth = 1;
    for (let i = 0; i <= size; i += step) {
      const a = g.screenXY(fit, i, 0);
      const b = g.screenXY(fit, i, size);
      cx.beginPath(); cx.moveTo(a[0], a[1]); cx.lineTo(b[0], b[1]); cx.stroke();
      const c = g.screenXY(fit, 0, i);
      const d = g.screenXY(fit, size, i);
      cx.beginPath(); cx.moveTo(c[0], c[1]); cx.lineTo(d[0], d[1]); cx.stroke();
    }
    cx.restore();
  }

  let fogCv = null;
  function applyFog(cx, fit, snap, w, h, dpr) {
    if (!fogCv) fogCv = document.createElement("canvas");
    const fog = fogCv;
    dpr = dpr || 1;
    const pw = Math.max(1, Math.floor(w * dpr));
    const ph = Math.max(1, Math.floor(h * dpr));
    if (fog.width !== pw || fog.height !== ph) {
      fog.width = pw;
      fog.height = ph;
    }
    const fx = fog.getContext("2d");
    fx.setTransform(dpr, 0, 0, dpr, 0, 0);
    fx.globalCompositeOperation = "source-over";
    fx.clearRect(0, 0, w, h);
    const size = fit.map_size;
    const c0 = g.screenXY(fit, 0, 0);
    const c1 = g.screenXY(fit, size, 0);
    const c2 = g.screenXY(fit, size, size);
    const c3 = g.screenXY(fit, 0, size);
    fx.beginPath();
    fx.moveTo(c0[0], c0[1]);
    fx.lineTo(c1[0], c1[1]);
    fx.lineTo(c2[0], c2[1]);
    fx.lineTo(c3[0], c3[1]);
    fx.closePath();
    fx.fillStyle = "rgba(6, 8, 6, 0.55)";
    fx.fill();
    fx.globalCompositeOperation = "destination-out";
    const sources = (snap.units || []).concat(snap.buildings || []);
    const dt = liveDt(snap);
    for (const u of sources) {
      const [wx, wz] = liveXZ(u, dt);
      const [x, y] = g.screenXY(fit, wx, wz);
      const [rx, ry] = g.visionEllipse(fit, visionR(u.kind, u.cls));
      const grad = fx.createRadialGradient(x, y, Math.max(2, rx * 0.45), x, y, rx);
      grad.addColorStop(0, "rgba(0,0,0,1)");
      grad.addColorStop(1, "rgba(0,0,0,0)");
      fx.fillStyle = grad;
      fx.beginPath();
      fx.ellipse(x, y, rx, ry, 0, 0, 7);
      fx.fill();
    }
    fx.globalCompositeOperation = "source-over";
    cx.drawImage(fog, 0, 0, w, h);
  }

  g.drawMinimap = function drawMinimap(cv, snap, opts) {
    if (!cv || !snap) return;
    const fog = !!(opts && opts.fog);
    const cx = cv.getContext("2d");
    const r = cv.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    cv.width = Math.max(1, r.width * dpr);
    cv.height = Math.max(1, r.height * dpr);
    cx.setTransform(dpr, 0, 0, dpr, 0, 0);
    cx.clearRect(0, 0, r.width, r.height);

    const map = snap.map || {};
    const size = Number(map.size) || 320;
    const fit = g.fittedIso(size, r.width, r.height);
    const scenery = map.scenery || [];

    cx.fillStyle = "#1A1C18";
    cx.fillRect(0, 0, r.width, r.height);
    drawGround(cx, fit, size);

    const dt = liveDt(snap);
    const bits = [];
    for (const s of scenery) {
      bits.push({ x: s.x, z: s.z, role: g.roleOf(s.k, []), color: "#888", fogged: false, kind: s.k });
    }
    if (snap.teams) {
      for (const t of snap.teams) {
        for (const b of t.buildings || []) bits.push({ x: b.x, z: b.z, role: g.roleOf(b.kind, b.cls), color: t.color, fogged: false, kind: b.kind });
        for (const u of t.units || []) {
          const [x, z] = liveXZ(u, dt);
          bits.push({ x, z, role: g.roleOf(u.kind, u.cls), color: t.color, fogged: false, kind: u.kind });
        }
      }
    } else {
      const meColor = (snap.scoreboard || []).find((s) => !s.hidden)?.color || "#D9561F";
      for (const b of snap.buildings || []) bits.push({ x: b.x, z: b.z, role: g.roleOf(b.kind, b.cls), color: meColor, fogged: false, kind: b.kind });
      for (const u of snap.units || []) {
        const [x, z] = liveXZ(u, dt);
        bits.push({ x, z, role: g.roleOf(u.kind, u.cls), color: meColor, fogged: false, kind: u.kind });
      }
      for (const e of snap.visible_enemies || []) {
        const [x, z] = liveXZ(e, e.fogged ? 0 : dt);
        bits.push({ x, z, role: g.roleOf(e.kind, e.cls), color: scoreColor(snap, e.owner), fogged: !!e.fogged, kind: e.kind });
      }
    }

    const terrain = bits.filter((b) => ["tree", "rock", "food", "stone", "metal"].includes(b.role));
    const actors = bits.filter((b) => !["tree", "rock", "food", "stone", "metal"].includes(b.role));
    terrain.sort((a, b) => g.drawOrderKey(a.x, a.z) - g.drawOrderKey(b.x, b.z));
    for (const b of terrain) {
      const [sx, sy] = g.screenXY(fit, b.x, b.z);
      let h = spriteH(fit, b.role);
      if (b.role === "tree") {
        const band = Math.abs(Math.floor(b.x * 3 + b.z * 7)) % 3;
        h *= [0.82, 1, 1.18][band];
      }
      g.drawSprite(cx, b.role, b.color, sx, sy, h, false);
    }
    if (fog) applyFog(cx, fit, snap, r.width, r.height, dpr);
    actors.sort((a, b) => g.drawOrderKey(a.x, a.z) - g.drawOrderKey(b.x, b.z));
    for (const b of actors) {
      const [sx, sy] = g.screenXY(fit, b.x, b.z);
      g.drawSprite(cx, b.role, b.color, sx, sy, spriteH(fit, b.role), b.fogged);
    }
  };

  g.loopMinimap = function loopMinimap(canvasId, getSnap, opts) {
    const cv = document.getElementById(canvasId);
    function frame() {
      g.drawMinimap(cv, getSnap(), opts);
      requestAnimationFrame(frame);
    }
    requestAnimationFrame(frame);
  };
})(window);
