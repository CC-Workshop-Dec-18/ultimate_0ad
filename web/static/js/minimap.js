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
    if (k === "food" || k === "berry" || k === "fish" || k === "game") return "food";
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
    const s = Math.max(0.35, fit.scale);
    const cap = (k, lo, hi) => Math.max(lo, Math.min(hi, s * k));
    if (role === "civic") return cap(40, 18, 176);
    if (role === "building" || role === "barracks" || role === "farmstead") return cap(24, 12, 110);
    if (role === "tree") return cap(18, 8, 88);
    if (role === "cavalry") return cap(24, 16, 120);
    if (role === "civilian") return cap(20, 14, 96);
    if (role === "siege") return cap(22, 12, 100);
    if (role === "food" || role === "stone" || role === "metal" || role === "rock") return cap(12, 7, 48);
    return cap(22, 15, 108);
  }

  function titleCase(s) {
    return String(s || "").replace(/\b\w/g, (c) => c.toUpperCase());
  }

  function prettyLabel(kind, role) {
    if (role === "civilian") return "Civilian";
    if (role === "civic") return "Civic centre";
    if (role === "cavalry") {
      const raw = String(kind || "").replace(/^cavalry_?/, "").replace(/_/g, " ").trim();
      if (!raw || raw === "cavalry") return "Cavalry";
      return "Cavalry " + titleCase(raw);
    }
    if (role === "infantry") {
      const raw = String(kind || "").replace(/_/g, " ").trim();
      if (!raw || raw === "infantry") return "Infantry";
      return titleCase(raw);
    }
    return "";
  }

  function showPersonLabel(h, role, zoom) {
    const z = zoom == null ? 0 : zoom;
    if (role === "civic") return z >= 1.8 && h >= 28;
    if (role === "infantry" || role === "cavalry" || role === "civilian") return z >= 4.2 && h >= 52;
    return false;
  }

  function groupNoun(role, n) {
    if (role === "civilian") return n === 1 ? "Civilian" : "Civilians";
    if (role === "cavalry") return n === 1 ? "Cavalry" : "Cavalry";
    return n === 1 ? "Infantry" : "Infantry";
  }

  function clusterUnitGroups(actors, fit, zoom) {
    const units = actors.filter((b) => (b.role === "infantry" || b.role === "cavalry" || b.role === "civilian") && !b.fogged);
    const thresh = zoom < 2.6 ? 72 : 44;
    const parent = units.map((_, i) => i);
    function find(i) {
      return parent[i] === i ? i : (parent[i] = find(parent[i]));
    }
    function uni(a, b) {
      a = find(a); b = find(b);
      if (a !== b) parent[a] = b;
    }
    const pts = units.map((u) => g.screenXY(fit, u.x, u.z));
    for (let i = 0; i < units.length; i++) {
      for (let j = i + 1; j < units.length; j++) {
        if (units[i].role !== units[j].role || units[i].color !== units[j].color) continue;
        if (Math.hypot(pts[i][0] - pts[j][0], pts[i][1] - pts[j][1]) > thresh) continue;
        uni(i, j);
      }
    }
    const buckets = new Map();
    for (let i = 0; i < units.length; i++) {
      const p = find(i);
      if (!buckets.has(p)) buckets.set(p, []);
      buckets.get(p).push(i);
    }
    const out = [];
    for (const idxs of buckets.values()) {
      let sx = 0, sy = 0;
      for (const i of idxs) { sx += pts[i][0]; sy += pts[i][1]; }
      const n = idxs.length;
      const seed = units[idxs[0]];
      const noun = groupNoun(seed.role, n);
      out.push({
        sx: sx / n,
        sy: sy / n,
        h: spriteH(fit, seed.role),
        n,
        text: n === 1 ? noun : n + " " + noun,
        role: seed.role,
      });
    }
    out.sort((a, b) => b.n - a.n);
    return out.slice(0, 8);
  }

  function labelY(sy, h, role) {
    return role === "civic" ? sy - h * 1.02 : sy - h * 0.78;
  }

  function countRole(units, role) {
    return (units || []).filter((u) => g.roleOf(u.kind, u.cls) === role).length;
  }

  function civicOf(buildings) {
    return (buildings || []).find((b) => g.roleOf(b.kind, b.cls) === "civic");
  }

  function collectHqBadges(snap) {
    if (!snap) return [];
    if (Array.isArray(snap.hq_badges) && snap.hq_badges.length) {
      const names = {};
      for (const t of snap.teams || []) names[t.player] = t.name || t.nation || t.slot || "";
      for (const s of snap.scoreboard || []) if (s.player != null && !names[s.player]) names[s.player] = s.name || s.team || "";
      return snap.hq_badges.map((b) => (b.name ? b : { ...b, name: names[b.player] || "" }));
    }
    const out = [];
    if (snap.teams) {
      for (const t of snap.teams) {
        const civic = civicOf(t.buildings);
        if (!civic) continue;
        const force = t.force || {};
        out.push({
          player: t.player,
          name: t.name || t.nation || t.slot || "",
          color: t.color || "#888",
          x: civic.x,
          z: civic.z,
          infantry: force.infantry != null ? force.infantry : countRole(t.units, "infantry"),
          civilians: force.civilians != null ? force.civilians : countRole(t.units, "civilian"),
        });
      }
      return out;
    }
    const civic = civicOf(snap.buildings);
    if (!civic) return out;
    const meColor = (snap.scoreboard || []).find((s) => !s.hidden)?.color || "#888";
    const force = snap.force || {};
    out.push({
      player: snap.me && snap.me.player,
      color: meColor,
      x: civic.x,
      z: civic.z,
      infantry: force.infantry != null ? force.infantry : countRole(snap.units, "infantry"),
      civilians: force.civilians != null ? force.civilians : countRole(snap.units, "civilian"),
    });
    return out;
  }
  g.collectHqBadges = collectHqBadges;

  function roundRect(cx, x, y, w, h, r) {
    const rr = Math.min(r, w / 2, h / 2);
    cx.beginPath();
    cx.moveTo(x + rr, y);
    cx.arcTo(x + w, y, x + w, y + h, rr);
    cx.arcTo(x + w, y + h, x, y + h, rr);
    cx.arcTo(x, y + h, x, y, rr);
    cx.arcTo(x, y, x + w, y, rr);
    cx.closePath();
  }

  const CHIP_MIN_FS = 11;
  g.CHIP_MIN_FS = CHIP_MIN_FS;
  const NARROW_CHIP_ZOOM = 2.4;
  /** Draw the chips? Always on a wide map; on a phone only from NARROW_CHIP_ZOOM in. Pure. */
  function showChips(narrow, zoom) {
    return !narrow || zoom >= NARROW_CHIP_ZOOM;
  }
  g.showChips = showChips;

  function hqBadgeKind(zoom) {
    if (!(zoom > 1.12)) return "pip";
    if (zoom < 1.55) return "compact";
    return "full";
  }
  g.hqBadgeKind = hqBadgeKind;

  function badgeHits(taken, x, y, w, h) {
    for (const t of taken) {
      const hh = t.h || h;
      if (Math.abs(t.x - x) * 2 < t.w + w && Math.abs(t.y - y) < (hh + h) / 2) return true;
    }
    return false;
  }

  function drawHqPip(cx, sx, sy, uh, color, taken) {
    const r = Math.max(4, Math.min(7, uh * 0.22));
    const px = sx;
    const py = sy - Math.max(5, uh * 0.28);
    if (badgeHits(taken, px, py, r * 2 + 6, r * 2 + 6)) return false;
    taken.push({ x: px, y: py, w: r * 2 + 8, h: r * 2 + 8 });
    cx.save();
    cx.beginPath();
    cx.arc(px, py, r, 0, Math.PI * 2);
    cx.fillStyle = color || "#888";
    cx.fill();
    cx.strokeStyle = "rgba(255,255,255,0.85)";
    cx.lineWidth = 1.4;
    cx.stroke();
    cx.restore();
    return true;
  }

  /** Is a point on the canvas (with a margin)? Labels of things off-screen are not drawn: pinned to the
      edge they stacked on each other and pointed at the wrong place. */
  function onCanvas(sx, sy, canvasW, canvasH, margin) {
    return sx >= -margin && sy >= -margin && sx <= canvasW + margin && sy <= canvasH + margin;
  }
  g.onCanvas = onCanvas;

  /** The camera that frames every civic centre (the mainland where the teams are) in a box, with room
      for the name and chip above each one and clear of panels along the edges (insets, in px).
      Frames by both width and height, so a tall phone box or a wide projector has no dead space.
      With no civic centres it is the whole map. Pure: same math as iso.js. */
  function framedCam(points, mapSize, width, height, insets) {
    const size = Number(mapSize) || 320;
    const pts = (points || []).filter((p) => p && isFinite(p.x) && isFinite(p.z));
    if (!pts.length || width <= 0 || height <= 0) return g.defaultCam(size, 1);
    const inset = Object.assign({ top: 0, right: 0, bottom: 0, left: 0 }, insets || {});
    const base = g.fittedIso(size, width, height);
    const iso = pts.map((p) => [p.x - p.z, -(p.x + p.z) * 0.5]);
    const xs = iso.map((v) => v[0]), ys = iso.map((v) => v[1]);
    const minX = Math.min(...xs), maxX = Math.max(...xs), minY = Math.min(...ys), maxY = Math.max(...ys);
    const side = width < 520 ? 52 : 80;      // half a chip, each side
    const above = width < 520 ? 62 : 84;     // name + chip over the civic centre
    const below = width < 520 ? 20 : 34;     // the civic centre's own sprite
    const left = inset.left + side, right = width - inset.right - side;
    const top = inset.top + above, bottom = height - inset.bottom - below;
    const availW = Math.max(40, right - left), availH = Math.max(40, bottom - top);
    const spanX = Math.max(size * 0.15, maxX - minX), spanY = Math.max(size * 0.08, maxY - minY);
    const scale = Math.min(availW / spanX, availH / spanY);
    const zoom = Math.min(4, Math.max(g.ZOOM_MIN, scale / base.scale));
    const s = base.scale * zoom;
    const centreX = (minX + maxX) / 2 - ((left + right) / 2 - width / 2) / s;
    const centreY = (minY + maxY) / 2 - ((top + bottom) / 2 - height / 2) / s;
    if (zoom <= g.ZOOM_MIN + 1e-6) return g.defaultCam(size, g.ZOOM_MIN);
    return { zoom: zoom, focus_x: (centreX - 2 * centreY) / 2, focus_z: (-2 * centreY - centreX) / 2 };
  }
  g.framedCam = framedCam;

  function drawHqBadge(cx, fit, badge, canvasW, canvasH, taken, narrow, zoom) {
    const uh = spriteH(fit, "civic");
    const [sx, sy] = g.screenXY(fit, badge.x, badge.z);
    if (!onCanvas(sx, sy, canvasW, canvasH, 0)) return;
    let kind = hqBadgeKind(zoom);
    if (kind === "pip") {
      drawHqPip(cx, sx, sy, uh, badge.color, taken);
      return;
    }
    // Never below 11px text (phones read 7px as noise): a crowded spot falls back to a pip instead.
    const baseFs = narrow ? 11 : 13;
    const zScale = Math.max(CHIP_MIN_FS / baseFs, kind === "compact" ? 0.72 : Math.max(0.78, Math.min(1, 0.5 + zoom * 0.26)));
    const fs = baseFs * zScale;
    const inf = String(badge.infantry == null ? 0 : badge.infantry);
    const civ = String(badge.civilians == null ? 0 : badge.civilians);
    cx.font = "700 " + fs + "px ui-sans-serif, system-ui, sans-serif";
    const infW = Math.max(10 * zScale, cx.measureText(inf).width);
    const civW = Math.max(10 * zScale, cx.measureText(civ).width);
    const icon = (narrow ? 8 : 10) * zScale;
    const padX = 8 * zScale;
    const gap = 7 * zScale;
    const bar = 4 * zScale;
    const tw = bar + padX + icon + 4 * zScale + infW + gap + icon + 4 * zScale + civW + padX;
    const th = Math.max(16 * zScale, fs + 12 * zScale);
    const ty = sy - uh * (kind === "compact" ? 0.7 : 0.92);
    const pos = g.clampLabel(sx, ty, tw, th, canvasW, canvasH, narrow ? 6 : 8);
    if (pos[1] - th < 2 || badgeHits(taken, pos[0], pos[1] - th / 2, tw, th + 10)) {
      drawHqPip(cx, sx, sy, uh, badge.color, taken);
      return;
    }
    taken.push({ x: pos[0], y: pos[1] - th / 2, w: tw, h: th + 10, chip: true, player: badge.player });
    const x = pos[0] - tw / 2;
    const y = pos[1] - th;
    cx.save();
    roundRect(cx, x, y, tw, th, 6 * zScale);
    cx.fillStyle = "rgba(12,12,14,0.92)";
    cx.fill();
    cx.strokeStyle = "rgba(255,255,255,0.12)";
    cx.lineWidth = 1;
    cx.stroke();
    cx.fillStyle = badge.color || "#888";
    cx.fillRect(x, y + 1, bar, th - 2);
    let cursor = x + bar + padX;
    const mid = y + th / 2;
    cx.fillStyle = badge.color || "#888";
    cx.beginPath();
    cx.arc(cursor + icon / 2, mid, icon / 2, 0, Math.PI * 2);
    cx.fill();
    cursor += icon + 4 * zScale;
    cx.fillStyle = "#F6F1E4";
    cx.font = "700 " + fs + "px ui-sans-serif, system-ui, sans-serif";
    cx.textAlign = "left";
    cx.textBaseline = "middle";
    cx.fillText(inf, cursor, mid + 0.5);
    cursor += infW + gap;
    cx.fillStyle = "#E8D5B5";
    cx.beginPath();
    cx.arc(cursor + icon / 2, mid, icon * 0.38, 0, Math.PI * 2);
    cx.fill();
    cursor += icon + 4 * zScale;
    cx.fillStyle = "#F6F1E4";
    cx.fillText(civ, cursor, mid + 0.5);
    cx.restore();
  }

  function drawTeamName(cx, fit, badge, canvasW, canvasH, taken, narrow) {
    if (!badge.name) return null;
    const uh = spriteH(fit, "civic");
    const [sx, sy] = g.screenXY(fit, badge.x, badge.z);
    if (!onCanvas(sx, sy, canvasW, canvasH, 0)) return null;
    const above = taken.filter((t) => !t.reserved && Math.abs(t.x - sx) < 60 && t.y < sy && t.y > sy - uh * 2.2);
    const top = above.reduce((m, t) => Math.min(m, t.y - (t.h || 0) / 2), sy - uh * 0.9);
    const fs = narrow ? 12 : 14;
    cx.save();
    cx.font = "800 " + fs + "px ui-sans-serif, system-ui, sans-serif";
    const tw = cx.measureText(badge.name).width + 14;
    const th = fs + 8;
    // Above the chip first; then higher or lower; then beside the team's own chip (left or right),
    // so a crowded corner never loses a name.
    const own = taken.find((t) => t.chip && t.player === badge.player);
    const lifted = (lift) => [sx, top - 4 - lift];
    const spots = [lifted(0)];
    if (own) {
      const side = own.w / 2 + tw / 2 + 4;
      spots.push([own.x + side, own.y + th / 2], [own.x - side, own.y + th / 2]);
    }
    spots.push(lifted(th + 4), lifted(-(th + 4)), lifted(2 * (th + 4)));
    let pos = null;
    for (const [px, py] of spots) {
      const p = g.clampLabel(px, py, tw, th, canvasW, canvasH, narrow ? 6 : 8);
      if (!badgeHits(taken, p[0], p[1] - th / 2, tw, th)) { pos = p; break; }
    }
    if (!pos) { cx.restore(); return null; }
    const x = pos[0] - tw / 2, y = pos[1] - th;
    roundRect(cx, x, y, tw, th, 5);
    cx.fillStyle = "rgba(12,12,14,0.88)";
    cx.fill();
    cx.lineWidth = 2;
    cx.strokeStyle = badge.color || "#888";
    cx.stroke();
    cx.fillStyle = "#FFFFFF";
    cx.textAlign = "center";
    cx.textBaseline = "middle";
    cx.fillText(badge.name, pos[0], y + th / 2 + 0.5);
    cx.restore();
    taken.push({ x: pos[0], y: y + th / 2, w: tw, h: th, name: true });
    return { x: x, y: y, w: tw, h: th };
  }

  function drawUnitLabel(cx, sx, sy, h, text, role, canvasW, canvasH) {
    if (!text) return;
    const narrow = (typeof window !== "undefined" && window.innerWidth < 520);
    const fs = Math.max(narrow ? 10 : 11, Math.min(narrow ? 13 : 15, h * 0.26));
    cx.font = "650 " + fs + "px ui-sans-serif, system-ui, sans-serif";
    cx.textAlign = "center";
    cx.textBaseline = "bottom";
    const tw = Math.max(36, cx.measureText(text).width);
    const ty = labelY(sy, h, role);
    const pad = narrow ? 8 : 10;
    const w = canvasW || (cx.canvas && cx.canvas.clientWidth) || 0;
    const ht = canvasH || (cx.canvas && cx.canvas.clientHeight) || 0;
    const pos = w && ht && g.clampLabel ? g.clampLabel(sx, ty, tw, fs, w, ht, pad) : [sx, ty];
    cx.lineJoin = "round";
    cx.lineWidth = Math.max(3.2, fs * 0.28);
    cx.strokeStyle = "rgba(10,12,8,0.88)";
    cx.strokeText(text, pos[0], pos[1]);
    cx.fillStyle = "#F6F1E4";
    cx.fillText(text, pos[0], pos[1]);
  }

  function gridLayer(cx, fit, size, step, alpha) {
    if (alpha < 0.015) return;
    cx.strokeStyle = "rgba(255,255,255," + alpha + ")";
    cx.lineWidth = 1;
    for (let i = 0; i <= size; i += step) {
      const a = g.screenXY(fit, i, 0);
      const b = g.screenXY(fit, i, size);
      cx.beginPath(); cx.moveTo(a[0], a[1]); cx.lineTo(b[0], b[1]); cx.stroke();
      const c = g.screenXY(fit, 0, i);
      const d = g.screenXY(fit, size, i);
      cx.beginPath(); cx.moveTo(c[0], c[1]); cx.lineTo(d[0], d[1]); cx.stroke();
    }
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
    gridLayer(cx, fit, size, 32, 0.055);
    gridLayer(cx, fit, size, 16, Math.max(0, Math.min(0.07, (fit.scale - 0.85) * 0.06)));
    gridLayer(cx, fit, size, 8, Math.max(0, Math.min(0.055, (fit.scale - 2.0) * 0.03)));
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

  const cams = new WeakMap();
  const ZOOM_MS = 240;
  const FLY_MS = 280;

  function snapCam(cam, next) {
    cam.zoom = next.zoom;
    cam.focus_x = next.focus_x;
    cam.focus_z = next.focus_z;
  }

  function applyNow(cam, next) {
    snapCam(cam, next);
    cam.anim = null;
  }

  function easeOut(u) {
    const t = Math.min(1, Math.max(0, u));
    return 1 - (1 - t) * (1 - t);
  }

  function queueZoom(cam, sx, sy, targetZoom) {
    cam.anim = {
      mode: "zoom",
      sx: sx,
      sy: sy,
      tz: Math.min(g.ZOOM_MAX, Math.max(g.ZOOM_MIN, targetZoom)),
      z0: cam.zoom,
      t0: performance.now(),
      dur: ZOOM_MS,
    };
  }

  function queueFly(cam, next) {
    cam.anim = {
      mode: "fly",
      tz: next.zoom,
      tfx: next.focus_x,
      tfz: next.focus_z,
      z0: cam.zoom,
      fx0: cam.focus_x,
      fz0: cam.focus_z,
      t0: performance.now(),
      dur: FLY_MS,
    };
  }

  function targetZoomOf(cam) {
    return cam.anim && (cam.anim.mode === "zoom" || cam.anim.mode === "fly") ? cam.anim.tz : cam.zoom;
  }

  function tickCam(cam, base, w, h) {
    const a = cam.anim;
    if (!a) return;
    if (a.mode === "fling") {
      const now = performance.now();
      const dt = Math.min(0.05, Math.max(0.001, (now - (a.last || a.t0)) / 1000));
      a.last = now;
      snapCam(cam, g.panCam(base, cam, w, h, a.vx * dt, a.vy * dt));
      const decay = Math.exp(-4.2 * dt);
      a.vx *= decay;
      a.vy *= decay;
      if (Math.hypot(a.vx, a.vy) < 40) cam.anim = null;
      return;
    }
    const u = easeOut((performance.now() - a.t0) / a.dur);
    if (a.mode === "zoom") {
      const z1 = a.z0 + (a.tz - a.z0) * u;
      const factor = cam.zoom ? z1 / cam.zoom : 1;
      snapCam(cam, g.zoomAt(base, cam, w, h, a.sx, a.sy, factor));
      if (u >= 1) cam.anim = null;
      return;
    }
    if (a.mode === "fly") {
      cam.zoom = a.z0 + (a.tz - a.z0) * u;
      cam.focus_x = a.fx0 + (a.tfx - a.fx0) * u;
      cam.focus_z = a.fz0 + (a.tfz - a.fz0) * u;
      if (u >= 1) {
        cam.zoom = a.tz;
        cam.focus_x = a.tfx;
        cam.focus_z = a.tfz;
        cam.anim = null;
      }
    }
  }

  function seedCam(cv, size, opts) {
    let cam = cams.get(cv);
    if (cam) return cam;
    const frame = (opts && opts.frame) || "map";
    const zoom = frame === "civic" ? 2.8 : 1.9;
    cam = g.defaultCam(size, zoom);
    cam.user = false;
    cam.framed = false;
    cam.anim = null;
    cams.set(cv, cam);
    return cam;
  }

  /** Panels along the map's edges that the framing keeps clear of: the full view's team list (left)
      and the zoom buttons (right). */
  function edgeInsets(cv) {
    const wrap = cv.closest && cv.closest(".mapwrap");
    const box = cv.getBoundingClientRect();
    const out = { top: 0, right: 0, bottom: 0, left: 0 };
    if (!wrap || !box.width) return out;
    const list = wrap.querySelector(".fv-teams");
    if (list) {
      const b = list.getBoundingClientRect();
      if (b.width && b.height && b.left - box.left < box.width / 3) out.left = Math.max(0, b.right - box.left);
    }
    const tools = wrap.querySelector(".map-tools");
    if (tools) {
      const b = tools.getBoundingClientRect();
      if (b.width && b.height) out.right = Math.max(0, box.right - b.left + 4);  // top (desktop) or bottom (phone)
    }
    return out;
  }

  function framedFor(cv, snap) {
    const r = cv.getBoundingClientRect();
    const size = Number((snap.map || {}).size) || 320;
    return framedCam(collectHqBadges(snap), size, r.width, r.height, edgeInsets(cv));
  }

  function boxKeyOf(cv) {
    const r = cv.getBoundingClientRect();
    return Math.round(r.width) + "x" + Math.round(r.height);
  }

  function frameOnce(cv, snap, opts) {
    const cam = cams.get(cv);
    if (!cam || cam.user) return;
    const boxKey = boxKeyOf(cv);
    // Frame again (without animation) when the box changes size, e.g. entering the full view,
    // until the viewer moves the map themselves.
    if (cam.framed && cam.framedBox === boxKey) return;
    const size = Number((snap.map || {}).size) || 320;
    if ((opts && opts.frame) === "civic") {
      if (cam.framed) { cam.framedBox = boxKey; return; }
      const civic = (snap.buildings || []).find((b) => g.roleOf(b.kind, b.cls) === "civic") || (snap.buildings || [])[0];
      if (civic) {
        cam.focus_x = civic.x;
        cam.focus_z = civic.z;
        cam.zoom = 2.8;
      }
    } else if (collectHqBadges(snap).length) {
      snapCam(cam, framedFor(cv, snap));
    } else {
      snapCam(cam, g.defaultCam(size, 1.9));
    }
    cam.framed = true;
    cam.framedBox = boxKey;
    cam.anim = null;
  }

  /** Where "fit" goes: every team's civic centre framed, or the whole map when none is known. */
  function fitCam(cv, snap) {
    const size = Number(((snap || {}).map || {}).size) || 320;
    return collectHqBadges(snap || {}).length > 1 ? framedFor(cv, snap) : g.defaultCam(size, 1);
  }

  function localXY(cv, e) {
    const r = cv.getBoundingClientRect();
    return [e.clientX - r.left, e.clientY - r.top, r.width, r.height];
  }

  function bindMap(cv, getSnap) {
    if (cv._arenaBound) return;
    cv._arenaBound = true;
    const pointers = new Map();
    let pinching = false;
    let lastPinch = 0;
    let lastMid = null;
    let dragging = false;
    let lastTap = 0;
    let didGesture = false;
    let lastMapPtr = null;
    let panVel = { vx: 0, vy: 0, t: 0, dt: 16 };

    function camNow() {
      return cams.get(cv);
    }
    function baseNow() {
      const r = cv.getBoundingClientRect();
      const snap = getSnap() || {};
      const size = Number((snap.map || {}).size) || 320;
      return g.fittedIso(size, r.width, r.height);
    }
    function markUser() {
      const cam = camNow();
      if (cam) cam.user = true;
    }

    function rememberPtr(e) {
      const [sx, sy] = localXY(cv, e);
      lastMapPtr = { x: sx, y: sy, at: performance.now() };
    }

    cv.addEventListener("pointermove", (e) => {
      if (!pointers.has(e.pointerId) && e.buttons === 0) rememberPtr(e);
    });

    cv.addEventListener("wheel", (e) => {
      e.preventDefault();
      const cam = camNow();
      if (!cam) return;
      const [sx, sy, w, h] = localXY(cv, e);
      lastMapPtr = { x: sx, y: sy, at: performance.now() };
      const base = baseNow();
      const pixelPinch = e.ctrlKey || e.metaKey;
      const mouseNotch = !pixelPinch && !e.deltaX && Math.abs(e.deltaY) >= 40;
      if (pixelPinch) {
        const factor = Math.pow(1.0022, -e.deltaY);
        applyNow(cam, g.zoomAt(base, cam, w, h, sx, sy, factor));
      } else if (mouseNotch) {
        const factor = Math.pow(1.0018, -e.deltaY);
        queueZoom(cam, sx, sy, targetZoomOf(cam) * factor);
      } else {
        cam.anim = null;
        snapCam(cam, g.panCam(base, cam, w, h, -e.deltaX, -e.deltaY));
      }
      markUser();
    }, { passive: false });

    cv.addEventListener("pointerdown", (e) => {
      if (e.button != null && e.button !== 0) return;
      rememberPtr(e);
      cv.setPointerCapture(e.pointerId);
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (pointers.size === 2) {
        pinching = true;
        dragging = false;
        const pts = [...pointers.values()];
        lastPinch = Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y) || 1;
        lastMid = { x: (pts[0].x + pts[1].x) / 2, y: (pts[0].y + pts[1].y) / 2 };
      } else if (pointers.size === 1 && !pinching) {
        dragging = true;
        panVel = { vx: 0, vy: 0, t: performance.now(), dt: 16 };
        const cam = camNow();
        if (cam) cam.anim = null;
        cv.classList.add("dragging");
      }
    });

    cv.addEventListener("pointermove", (e) => {
      if (!pointers.has(e.pointerId)) return;
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      const cam = camNow();
      if (!cam) return;
      const r = cv.getBoundingClientRect();
      const base = baseNow();
      if (pointers.size >= 2) {
        const pts = [...pointers.values()];
        const dist = Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y) || 1;
        const mid = { x: (pts[0].x + pts[1].x) / 2, y: (pts[0].y + pts[1].y) / 2 };
        if (lastPinch) {
          const sx = mid.x - r.left, sy = mid.y - r.top;
          applyNow(cam, g.zoomAt(base, cam, r.width, r.height, sx, sy, dist / lastPinch));
        }
        if (lastMid) {
          snapCam(cam, g.panCam(baseNow(), cam, r.width, r.height, mid.x - lastMid.x, mid.y - lastMid.y));
        }
        lastPinch = dist;
        lastMid = mid;
        didGesture = true;
        markUser();
      } else if (dragging && pointers.size === 1) {
        if (Math.abs(e.movementX) + Math.abs(e.movementY) > 2) didGesture = true;
        cam.anim = null;
        snapCam(cam, g.panCam(base, cam, r.width, r.height, e.movementX, e.movementY));
        const now = performance.now();
        const dt = Math.max(1, now - (panVel.t || now));
        panVel = { vx: e.movementX / dt * 1000, vy: e.movementY / dt * 1000, t: now, dt };
        markUser();
      }
    });

    function endPointer(e) {
      pointers.delete(e.pointerId);
      if (pointers.size < 2) {
        pinching = false;
        lastPinch = 0;
        lastMid = null;
      }
      if (pointers.size === 0) {
        const held = performance.now() - panVel.t;
        const speed = Math.hypot(panVel.vx, panVel.vy);
        const pause = Math.max(48, (panVel.dt || 16) * 2.5);
        if (dragging && didGesture && held < pause && speed > 80) {
          const cam = camNow();
          if (cam) cam.anim = { mode: "fling", vx: panVel.vx, vy: panVel.vy, t0: performance.now(), last: performance.now() };
        }
        dragging = false;
        cv.classList.remove("dragging");
        try { cv.releasePointerCapture(e.pointerId); } catch (_) { /* already */ }
        if (e.pointerType === "touch" && !didGesture) {
          const now = performance.now();
          if (now - lastTap < 280) {
            const cam = camNow();
            if (cam) {
              const [sx, sy, w, h] = localXY(cv, e);
              queueZoom(cam, sx, sy, targetZoomOf(cam) * 1.65);
              markUser();
            }
            lastTap = 0;
          } else lastTap = now;
        }
        didGesture = false;
      }
    }
    cv.addEventListener("pointerup", endPointer);
    cv.addEventListener("pointercancel", endPointer);
    cv.addEventListener("lostpointercapture", (e) => { pointers.delete(e.pointerId); });

    cv.addEventListener("dblclick", (e) => {
      e.preventDefault();
      const cam = camNow();
      if (!cam) return;
      const [sx, sy] = localXY(cv, e);
      queueZoom(cam, sx, sy, targetZoomOf(cam) * 1.65);
      markUser();
    });

    cv.addEventListener("contextmenu", (e) => e.preventDefault());
    cv.addEventListener("gesturestart", (e) => e.preventDefault());
    cv.addEventListener("gesturechange", (e) => e.preventDefault());

    function unitScreenPoints() {
      const cam = camNow();
      const snap = getSnap() || {};
      if (!cam) return [];
      const r = cv.getBoundingClientRect();
      const size = Number((snap.map || {}).size) || 320;
      const fit = g.camFit(g.fittedIso(size, r.width, r.height), cam, r.width, r.height);
      const pts = [];
      const add = (x, z) => {
        const p = g.screenXY(fit, Number(x) || 0, Number(z) || 0);
        pts.push({ x: p[0], y: p[1], wx: Number(x) || 0, wz: Number(z) || 0 });
      };
      if (snap.teams) {
        for (const t of snap.teams) {
          for (const b of t.buildings || []) add(b.x, b.z);
          for (const u of t.units || []) add(u.x, u.z);
        }
      } else {
        for (const b of snap.buildings || []) add(b.x, b.z);
        for (const u of snap.units || []) add(u.x, u.z);
      }
      return pts;
    }

    const wrap = cv.closest(".mapwrap") || cv.parentElement;
    if (wrap) {
      wrap.querySelectorAll("[data-zoom]").forEach((btn) => {
        btn.addEventListener("click", (e) => {
          e.preventDefault();
          const cam = camNow();
          if (!cam) return;
          const r = cv.getBoundingClientRect();
          const act = btn.getAttribute("data-zoom");
          if (act === "fit") {
            queueFly(cam, fitCam(cv, getSnap()));
            cam.user = false;
            cam.framedBox = boxKeyOf(cv);
          } else {
            const factor = act === "in" ? 1.45 : 1 / 1.45;
            const units = unitScreenPoints();
            const recent = lastMapPtr && performance.now() - lastMapPtr.at < 12000;
            const cursor = recent ? [lastMapPtr.x, lastMapPtr.y] : null;
            const on = units.filter((p) => p.x >= 0 && p.x <= r.width && p.y >= 0 && p.y <= r.height);
            if (!cursor && !on.length && units.length) {
              let best = units[0], bestD = Infinity;
              const cx = r.width / 2, cy = r.height / 2;
              for (const p of units) {
                const d = (p.x - cx) * (p.x - cx) + (p.y - cy) * (p.y - cy);
                if (d < bestD) { bestD = d; best = p; }
              }
              queueFly(cam, { zoom: targetZoomOf(cam) * factor, focus_x: best.wx, focus_z: best.wz });
            } else {
              const pt = g.buttonZoomPoint(r.width, r.height, cursor, on.map((p) => [p.x, p.y]));
              queueZoom(cam, pt[0], pt[1], targetZoomOf(cam) * factor);
            }
          }
          markUser();
        });
      });
    }
  }

  /** The map's controls over the canvas, as label boxes (centre x/y, w, h) no label may overlap. */
  function reservedAreas(cv, canvasBox) {
    const wrap = cv.closest(".mapwrap");
    if (!wrap) return [];
    const out = [];
    wrap.querySelectorAll(".map-tools, .fv-open, .fv-teams, .fv-chips, .map-caption").forEach((el) => {
      const b = el.getBoundingClientRect();
      if (!b.width || !b.height) return;
      out.push({ x: b.left - canvasBox.left + b.width / 2, y: b.top - canvasBox.top + b.height / 2, w: b.width + 8, h: b.height + 8, reserved: true });
    });
    return out;
  }

  g.drawMinimap = function drawMinimap(cv, snap, opts) {
    if (!cv || !snap) return;
    const fog = !!(opts && opts.fog);
    const cx = cv.getContext("2d");
    const r = cv.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    const pixelW = Math.max(1, Math.round(r.width * dpr));
    const pixelH = Math.max(1, Math.round(r.height * dpr));
    if (cv.width !== pixelW) cv.width = pixelW;
    if (cv.height !== pixelH) cv.height = pixelH;
    cx.setTransform(dpr, 0, 0, dpr, 0, 0);
    cx.imageSmoothingEnabled = true;
    if (cx.imageSmoothingQuality) cx.imageSmoothingQuality = "high";
    cx.clearRect(0, 0, r.width, r.height);

    const map = snap.map || {};
    const size = Number(map.size) || 320;
    const base = g.fittedIso(size, r.width, r.height);
    const cam = seedCam(cv, size, opts);
    frameOnce(cv, snap, opts);
    tickCam(cam, base, r.width, r.height);
    const fit = g.camFit(base, cam, r.width, r.height);
    const scenery = map.scenery || [];

    cx.fillStyle = "#1A1C18";
    cx.fillRect(0, 0, r.width, r.height);
    drawGround(cx, fit, size);

    const dt = liveDt(snap);
    const bits = [];
    for (const s of scenery) {
      bits.push({ x: s.x, z: s.z, role: g.roleOf(s.k, []), color: "#888", fogged: s.visible === false, kind: s.k });
    }
    if (snap.teams) {
      for (const t of snap.teams) {
        for (const b of t.buildings || []) bits.push({ x: b.x, z: b.z, role: g.roleOf(b.kind, b.cls), color: t.color, fogged: false, kind: b.kind, player: t.player });
        for (const u of t.units || []) {
          const [x, z] = liveXZ(u, dt);
          bits.push({ x, z, role: g.roleOf(u.kind, u.cls), color: t.color, fogged: false, kind: u.kind, player: t.player });
        }
      }
    } else {
      const meColor = (snap.scoreboard || []).find((s) => !s.hidden)?.color || "#888";
      const mePlayer = snap.me ? snap.me.player : null;
      for (const b of snap.buildings || []) bits.push({ x: b.x, z: b.z, role: g.roleOf(b.kind, b.cls), color: meColor, fogged: false, kind: b.kind, player: mePlayer });
      for (const u of snap.units || []) {
        const [x, z] = liveXZ(u, dt);
        bits.push({ x, z, role: g.roleOf(u.kind, u.cls), color: meColor, fogged: false, kind: u.kind, player: mePlayer });
      }
      for (const e of snap.visible_enemies || []) {
        const [x, z] = liveXZ(e, e.fogged ? 0 : dt);
        bits.push({ x, z, role: g.roleOf(e.kind, e.cls), color: scoreColor(snap, e.owner), fogged: !!e.fogged, kind: e.kind, player: e.owner });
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
      g.drawSprite(cx, b.role, b.color, sx, sy, h, !!b.fogged);
    }
    if (fog) applyFog(cx, fit, snap, r.width, r.height, dpr);
    actors.sort((a, b) => g.drawOrderKey(a.x, a.z) - g.drawOrderKey(b.x, b.z));
    // What is under the pointer: team names, civic centres and units, for the full view's tooltips.
    const hits = { names: [], civics: [], units: [] };
    for (const b of actors) {
      const [sx, sy] = g.screenXY(fit, b.x, b.z);
      const uh = spriteH(fit, b.role);
      g.drawSprite(cx, b.role, b.color, sx, sy, uh, b.fogged);
      if (b.fogged || b.player == null || sx < -20 || sy < -20 || sx > r.width + 20 || sy > r.height + 20) continue;
      if (b.role === "civic") hits.civics.push({ player: b.player, x: sx, y: sy - uh * 0.4, r: Math.max(10, uh * 0.6), wx: b.x, wz: b.z });
      else hits.units.push({ player: b.player, x: sx, y: sy - uh * 0.35, r: Math.max(6, uh * 0.4), kind: b.kind, role: b.role });
    }
    // A page's own layer over the units, under the names (the round replay's fights).
    if (opts && typeof opts.overlay === "function") opts.overlay(cx, fit, r.width, r.height, snap);
    const taken = reservedAreas(cv, r);
    const narrow = r.width < 520;
    const badges = collectHqBadges(snap);
    // Phones at the fitted view: names only (11px chips for 8 teams don't fit a 360px map); the
    // infantry · civilians chips appear once zoomed in, and a tap on a team shows its card.
    if (showChips(narrow, cam.zoom)) {
      for (const badge of badges) {
        drawHqBadge(cx, fit, badge, r.width, r.height, taken, narrow, cam.zoom);
      }
    }
    // Every team's name above its civic centre, always: the colours alone don't say who is who.
    for (const badge of badges) {
      const box = drawTeamName(cx, fit, badge, r.width, r.height, taken, narrow);
      if (box) hits.names.push({ player: badge.player, x: box.x, y: box.y, w: box.w, h: box.h, wx: badge.x, wz: badge.z });
    }
    cv._arenaHits = hits;
    function tryLabel(sx, sy, uh, text, role) {
      if (!text) return false;
      if (sx < -40 || sx > r.width + 40 || sy < -40 || sy > r.height + 40) return false;
      const fs = Math.max(narrow ? 10 : 11, Math.min(narrow ? 13 : 15, uh * 0.26));
      const tw = Math.max(36, text.length * fs * 0.62);
      const ty = labelY(sy, uh, role);
      const pos = g.clampLabel(sx, ty, tw, fs, r.width, r.height, narrow ? 8 : 10);
      for (const t of taken) {
        const hh = t.h || fs + 14;
        if (Math.abs(t.x - pos[0]) * 2 < t.w + tw && Math.abs(t.y - pos[1]) < hh) return false;
      }
      taken.push({ x: pos[0], y: pos[1], w: tw, h: fs + 14 });
      drawUnitLabel(cx, sx, sy, uh, text, role, r.width, r.height);
      return true;
    }
    const candidates = [];
    if (cam.zoom < 4.2) {
      for (const grp of clusterUnitGroups(actors, fit, cam.zoom)) {
        if (badges.length && (grp.role === "infantry" || grp.role === "civilian")) continue;
        candidates.push({ pri: grp.n, sx: grp.sx, sy: grp.sy, h: grp.h, text: grp.text, role: grp.role });
      }
    }
    for (const b of actors.slice().reverse()) {
      if (b.fogged) continue;
      const uh = spriteH(fit, b.role);
      if (b.role === "civic") {
        if (badges.length) continue;
        if (!showPersonLabel(uh, b.role, cam.zoom)) continue;
        const [sx, sy] = g.screenXY(fit, b.x, b.z);
        candidates.push({ pri: 1000, sx, sy, h: uh, text: prettyLabel(b.kind, b.role), role: b.role });
        continue;
      }
      if (cam.zoom < 4.2) continue;
      if (!showPersonLabel(uh, b.role, cam.zoom)) continue;
      const [sx, sy] = g.screenXY(fit, b.x, b.z);
      candidates.push({ pri: 1, sx, sy, h: uh, text: prettyLabel(b.kind, b.role), role: b.role });
    }
    candidates.sort((a, b) => b.pri - a.pri);
    for (const c of candidates) {
      tryLabel(c.sx, c.sy, c.h, c.text, c.role);
    }
  };

  // Units glide between snapshots (vx, vz) for up to 0.7 s; after that a frame would be identical.
  const moving = new WeakMap();
  function isGliding(snap) {
    if (!snap || snap._at == null || performance.now() - snap._at > 750) return false;
    if (!moving.has(snap)) {
      const all = (snap.units || []).concat(snap.visible_enemies || [], ...(snap.teams || []).map((t) => t.units || []));
      moving.set(snap, all.some((u) => Number(u.vx) || Number(u.vz)));
    }
    return moving.get(snap);
  }

  /** What a frame depends on: draw again only when one of these changes (no needless repaints). */
  function frameKey(cv, snap) {
    const r = cv.getBoundingClientRect();
    const cam = cams.get(cv) || {};
    return [snap, snap && snap._at, snap && snap.step, snap && snap.t, r.width, r.height, window.devicePixelRatio || 1, cam.zoom, cam.focus_x, cam.focus_z, cv._arenaDirty || 0];
  }
  function sameKey(a, b) {
    if (!a || a.length !== b.length) return false;
    for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return false;
    return true;
  }

  g.loopMinimap = function loopMinimap(canvasId, getSnap, opts) {
    const cv = document.getElementById(canvasId);
    if (cv) bindMap(cv, getSnap);
    let lastKey = null;
    let stopped = false;
    function frame() {
      if (stopped) return;
      const snap = getSnap();
      if (cv && snap) {
        const cam = cams.get(cv);
        const key = frameKey(cv, snap);
        if ((cam && cam.anim) || isGliding(snap) || !sameKey(lastKey, key)) {
          g.drawMinimap(cv, snap, opts);
          lastKey = frameKey(cv, snap);
        }
      }
      requestAnimationFrame(frame);
    }
    requestAnimationFrame(frame);
    return function stop() { stopped = true; };
  };

  /** Camera moves for other scripts (the full view): fly to a point, zoom, pan, fit the map. */
  g.mapCamera = function mapCamera(cv, getSnap) {
    const size = () => Number(((getSnap() || {}).map || {}).size) || 320;
    const box = () => cv.getBoundingClientRect();
    const cam = () => cams.get(cv);
    return {
      flyTo(x, z, zoom) {
        const c = cam();
        if (!c) return;
        queueFly(c, g.clampCam({ zoom: zoom || Math.max(c.zoom, 3.2), focus_x: Number(x), focus_z: Number(z) }, size()));
        c.user = true;
      },
      zoomBy(factor) {
        const c = cam();
        if (!c) return;
        const r = box();
        queueZoom(c, r.width / 2, r.height / 2, targetZoomOf(c) * factor);
        c.user = true;
      },
      pan(dx, dy) {
        const c = cam();
        if (!c) return;
        const r = box();
        c.anim = null;
        snapCam(c, g.panCam(g.fittedIso(size(), r.width, r.height), c, r.width, r.height, dx, dy));
        c.user = true;
      },
      fit() {
        const c = cam();
        if (!c) return;
        queueFly(c, fitCam(cv, getSnap()));
        c.user = false;
        c.framedBox = boxKeyOf(cv);
      },
    };
  };
})(window);
