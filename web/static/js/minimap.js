/* Minimap: labeled terrain, civic centres, infantry, cavalry, civilians, fog. */
(function (g) {
  function visionR(kind, cls) {
    const role = g.roleOf ? g.roleOf(kind, cls) : null;
    if (kind === "civic_centre" || (cls || []).includes("civic") || role === "civic") return 92;
    if ((cls || []).includes("cavalry") || (kind || "").startsWith("cavalry") || role === "cavalry") return 86;
    if ((cls || []).includes("worker") || kind === "citizen" || role === "civilian") return 34;
    if (kind === "house" || (cls || []).includes("building") || role === "building") return 40;
    return 78;
  }

  g.roleOf = function roleOf(kind, cls) {
    const k = (kind || "").toLowerCase();
    const c = (cls || []).map((x) => String(x).toLowerCase());
    if (k === "civic_centre" || c.includes("civic")) return "civic";
    if (["house", "barracks", "farmstead", "storehouse", "wall", "tower", "fortress", "temple"].includes(k) || c.includes("building"))
      return "building";
    if (c.includes("worker") || ["citizen", "female_citizen", "female"].includes(k)) return "civilian";
    if (c.includes("cavalry") || k.startsWith("cavalry")) return "cavalry";
    if (c.includes("siege") || k.includes("siege")) return "siege";
    if (c.includes("ship") || k.includes("ship") || k.includes("boat")) return "ship";
    return "infantry";
  };

  function scoreColor(snap, player) {
    const rows = snap.scoreboard || (snap.teams || []).map((t) => t);
    const row = rows.find((r) => Number(r.player) === Number(player));
    return row && row.color ? row.color : "#888";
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
    const scenery = map.scenery || [];
    let cxw = size / 2, czw = size / 2, span = size;
    if (fog && snap.units && snap.units.length) {
      const src = snap.units;
      cxw = src.reduce((a, b) => a + b.x, 0) / src.length;
      czw = src.reduce((a, b) => a + b.z, 0) / src.length;
      span = size * 0.72;
    }
    const sc = Math.min(r.width, r.height) / span;
    const ox = r.width / 2 - cxw * sc;
    const oy = r.height / 2 + czw * sc;
    const P = (x, z) => [ox + x * sc, oy - z * sc];

    const grass = cx.createLinearGradient(0, 0, 0, r.height);
    grass.addColorStop(0, "#354832");
    grass.addColorStop(1, "#2A3A28");
    cx.fillStyle = grass;
    cx.fillRect(0, 0, r.width, r.height);

    for (const s of scenery) {
      const [x, y] = P(s.x, s.z);
      if (s.k === "tree") {
        cx.fillStyle = "#4C6A3C";
        cx.beginPath();
        cx.moveTo(x, y - 3);
        cx.lineTo(x + 2.2, y + 1.8);
        cx.lineTo(x - 2.2, y + 1.8);
        cx.closePath();
        cx.fill();
      } else {
        cx.fillStyle = "#9A9688";
        cx.beginPath();
        cx.moveTo(x, y - 2);
        cx.lineTo(x + 2, y);
        cx.lineTo(x, y + 2);
        cx.lineTo(x - 2, y);
        cx.closePath();
        cx.fill();
      }
    }

    const ownUnits = fog ? (snap.units || []).concat(snap.buildings || []) : [];
    if (fog) {
      cx.fillStyle = "rgba(8,10,8,0.62)";
      cx.fillRect(0, 0, r.width, r.height);
      cx.globalCompositeOperation = "destination-out";
      for (const u of ownUnits) {
        const [x, y] = P(u.x, u.z);
        const rr = visionR(u.kind, u.cls) * sc;
        const grad = cx.createRadialGradient(x, y, rr * 0.5, x, y, rr);
        grad.addColorStop(0, "rgba(0,0,0,1)");
        grad.addColorStop(1, "rgba(0,0,0,0)");
        cx.fillStyle = grad;
        cx.beginPath();
        cx.arc(x, y, rr, 0, 7);
        cx.fill();
      }
      cx.globalCompositeOperation = "source-over";
    }

    function stamp(u, color, fogged) {
      const [x, y] = P(u.x, u.z);
      const role = g.roleOf(u.kind, u.cls);
      cx.globalAlpha = fogged ? 0.38 : 1;
      cx.fillStyle = color;
      cx.strokeStyle = fogged ? "rgba(255,255,255,0.35)" : "#111";
      cx.lineWidth = 1;
      if (role === "civic") {
        const s = 8;
        cx.fillRect(x - s, y - s, s * 2, s * 2);
        cx.strokeRect(x - s, y - s, s * 2, s * 2);
        cx.strokeStyle = "#fff";
        cx.strokeRect(x - 3, y - 3, 6, 6);
      } else if (role === "building") {
        const s = 4.5;
        cx.fillRect(x - s, y - s, s * 2, s * 2);
        cx.strokeRect(x - s, y - s, s * 2, s * 2);
      } else if (role === "cavalry") {
        cx.beginPath();
        cx.arc(x, y, 5.2, 0, 7);
        cx.fill();
        cx.strokeStyle = "#fff";
        cx.lineWidth = 1.6;
        cx.stroke();
      } else if (role === "civilian") {
        cx.beginPath();
        cx.arc(x, y, 2.5, 0, 7);
        cx.fill();
        cx.stroke();
      } else if (role === "siege") {
        cx.beginPath();
        cx.moveTo(x, y - 6);
        cx.lineTo(x + 5, y + 4);
        cx.lineTo(x - 5, y + 4);
        cx.closePath();
        cx.fill();
        cx.stroke();
      } else {
        cx.beginPath();
        cx.arc(x, y, 3.7, 0, 7);
        cx.fill();
        cx.stroke();
      }
      cx.globalAlpha = 1;
    }

    if (snap.teams) {
      for (const t of snap.teams) {
        for (const b of t.buildings || []) stamp(b, t.color, false);
        for (const u of t.units || []) stamp(u, t.color, false);
      }
    } else {
      const meColor = (snap.scoreboard || []).find((s) => !s.hidden)?.color || "#D9561F";
      for (const b of snap.buildings || []) stamp(b, meColor, false);
      for (const u of snap.units || []) stamp(u, meColor, false);
      for (const e of snap.visible_enemies || []) stamp(e, scoreColor(snap, e.owner), !!e.fogged);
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
