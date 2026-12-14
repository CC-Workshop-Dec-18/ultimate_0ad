/* Minimap: terrain dots, units/buildings, optional fog for the team view. */
(function (g) {
  function visionR(kind, cls) {
    const c = cls || [];
    if (kind === "civic_centre" || c.includes("civic")) return 92;
    if (c.includes("cavalry") || kind.startsWith("cavalry")) return 86;
    if (c.includes("worker") || kind === "citizen") return 34;
    if (kind === "house" || c.includes("building")) return 40;
    return 78;
  }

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
      span = size * 0.7;
    }
    const sc = Math.min(r.width, r.height) / span;
    const ox = r.width / 2 - cxw * sc;
    const oy = r.height / 2 + czw * sc;
    const P = (x, z) => [ox + x * sc, oy - z * sc];

    for (const s of scenery) {
      const [x, y] = P(s.x, s.z);
      cx.fillStyle = s.k === "tree" ? "#3F5A36" : "#8A8A80";
      cx.fillRect(x, y, 2, 2);
    }

    const ownUnits = fog ? (snap.units || []).concat(snap.buildings || []) : [];
    if (fog) {
      cx.fillStyle = "rgba(0,0,0,0.55)";
      cx.fillRect(0, 0, r.width, r.height);
      cx.globalCompositeOperation = "destination-out";
      for (const u of ownUnits) {
        const [x, y] = P(u.x, u.z);
        const rr = visionR(u.kind, u.cls) * sc;
        const grad = cx.createRadialGradient(x, y, rr * 0.55, x, y, rr);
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
      cx.globalAlpha = fogged ? 0.35 : 1;
      cx.fillStyle = color;
      const cls = u.cls || [];
      const building = u.kind === "civic_centre" || cls.includes("building") || cls.includes("civic") ||
        ["house", "barracks", "farmstead", "storehouse", "civic_centre"].includes(u.kind);
      if (building) {
        const s = u.kind === "civic_centre" || cls.includes("civic") ? 7 : 5;
        cx.fillRect(x - s, y - s, s * 2, s * 2);
        cx.strokeStyle = "#000";
        cx.lineWidth = 1;
        cx.strokeRect(x - s, y - s, s * 2, s * 2);
      } else {
        const rad = cls.includes("cavalry") || (u.kind || "").startsWith("cavalry") ? 5
          : cls.includes("worker") || u.kind === "citizen" ? 2.4 : 3.6;
        cx.beginPath();
        cx.arc(x, y, rad, 0, 7);
        cx.fill();
        if (cls.includes("cavalry") || (u.kind || "").startsWith("cavalry")) {
          cx.strokeStyle = "#fff";
          cx.stroke();
        }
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
