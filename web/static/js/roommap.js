/* The room map (web/room_map.py, GET /api/room): where each team sits, as people facing the screen see it.
   One renderer, three places: the projector page /admin/roster (huge, live, editable by the admin), the
   "You're on Persia" box on /setup and the team page (small, your team marked). Pure parts exported for node. */
const ArenaRoom = {
  /** 'back left': where a team sits; "" if not on the map. Pure. */
  zoneOf(room, slug) {
    const zone = ((room && room.zones) || []).find((z) => z.team && z.team === slug);
    return zone ? zone.label : "";
  },
  /** Dark text on a light team colour, white on a dark one (the same rule as everywhere). Pure. */
  inkOn(color) {
    let raw = String(color || "").replace("#", "");
    if (raw.length === 3) raw = raw.split("").map((c) => c + c).join("");
    const [r, g, b] = [0, 2, 4].map((i) => parseInt(raw.slice(i, i + 2), 16));
    if ([r, g, b].some(Number.isNaN)) return "#ffffff";
    return 0.299 * r + 0.587 * g + 0.114 * b > 160 ? "#1c1c1e" : "#ffffff";
  },
  /** Drag one zone onto another: the two swap. Pure. */
  swapSeats(seats, from, to) {
    const out = (seats || []).slice();
    if (from < 0 || to < 0 || from >= out.length || to >= out.length) return out;
    [out[from], out[to]] = [out[to], out[from]];
    return out;
  },
  /** The map as HTML: each zone's position and team name, never people's names. opts: {big: projector size,
      mine: your team's slug, editable: draggable}. Pure. */
  mapHtml(room, opts) {
    const o = opts || {};
    const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
    const zones = ((room && room.zones) || []).map((z) => {
      const isMine = !!o.mine && z.team === o.mine;
      const classes = ["rm-zone", z.team ? "" : "is-empty", isMine ? "is-mine" : "", o.mine && !isMine ? "is-other" : ""].filter(Boolean).join(" ");
      const style = `grid-row:${z.row} / span ${z.row_span || 1};grid-column:${z.column} / span ${z.column_span || 1};` +
        (z.team ? `--team:${esc(z.color || "#888")};--ink:${ArenaRoom.inkOn(z.color)}` : "");
      return `<div class="${classes}" style="${style}" data-index="${esc(z.index)}"${o.editable && z.team ? ' draggable="true"' : ""}>` +
        `<span class="rm-corner">${esc(z.label)}</span><b class="rm-name">${z.team ? esc(z.name || z.team) : "empty table"}</b>` +
        `${isMine && !o.big ? '<span class="rm-you">you</span>' : ""}</div>`;
    }).join("");
    return `<div class="rm-map${o.big ? " is-big" : " is-small"}"><div class="rm-screen">SCREEN (front of the room)</div>` +
      `<div class="rm-grid" style="--rows:${(room && room.rows) || 2};--columns:${(room && room.columns) || 4}">${zones}</div></div>`;
  },
};
/** Where the team sits after the break, in words (Mason: joining only collects names; nobody moves before the break).
    Pure. */
ArenaRoom.whereText = function whereText(where, short) {
  return short ? `After the break: ${where}` : `After the break, your team sits together: ${where}.`;
};
if (typeof module !== "undefined" && module.exports) module.exports = ArenaRoom;
if (typeof window !== "undefined") window.ArenaRoom = ArenaRoom;  // teamview.js reads it as root.ArenaRoom

if (typeof document !== "undefined") {
  /** /setup's box and the team page: the small map with your team marked, and where it sits after the break. Fails soft. */
  ArenaRoom.showSmall = async function showSmall(mapNode, labelNode, slug, tournamentId, short) {
    if (!mapNode || !slug) return false;
    try {
      const response = await fetch("/api/room" + (tournamentId ? "?tournament=" + encodeURIComponent(tournamentId) : ""), { cache: "no-store" });
      if (!response.ok) return false;
      const room = await response.json();
      const where = ArenaRoom.zoneOf(room, slug);
      if (!where) return false;
      mapNode.innerHTML = ArenaRoom.mapHtml(room, { mine: slug });
      mapNode.hidden = false;
      if (labelNode) { labelNode.textContent = ArenaRoom.whereText(where, short); labelNode.hidden = false; }
      return true;
    } catch (_) { return false; /* fail soft: the rest of the page still works */ }
  };

  /** /admin/roster: the projector page. Live every 3 s; the grid picker and drag-to-swap save for this tournament. */
  ArenaRoom.startRoster = function startRoster() {
    const roomNode = document.getElementById("rm-room");
    const picker = document.getElementById("rm-layout");
    const status = document.getElementById("rm-status");
    let room = null;
    let shown = "";
    let isBusy = false;
    const key = (() => { try { return localStorage.getItem("arena_admin_key") || ""; } catch (_) { return ""; } })();
    const headers = { "Content-Type": "application/json", ...(key ? { Authorization: "Bearer " + key } : {}) };
    const say = (text) => { status.textContent = text || ""; };

    function paint() {
      if (!room) return;
      const html = room.zones.some((z) => z.team) ? ArenaRoom.mapHtml(room, { big: true, editable: true })
        : '<p class="rm-empty">No teams yet: create a tournament first.</p>';
      if (html !== shown) { shown = html; roomNode.innerHTML = html; }
      if (!picker.options.length) picker.innerHTML = room.layouts.map((l) => `<option value="${l.key}">${l.title}</option>`).join("");
      picker.value = room.layout;
    }

    async function load() {
      if (isBusy) return;
      try {
        const response = await fetch("/api/room", { cache: "no-store" });
        if (response.ok) { room = await response.json(); paint(); }
      } catch (_) { /* the next tick tries again */ }
    }

    async function save(layout, seats) {
      isBusy = true;
      say("Saving…");
      try {
        const response = await fetch("/api/admin/room", { method: "PUT", headers, body: JSON.stringify({ layout, seats }) });
        const body = await response.json();
        if (response.ok) { room = body; paint(); say("Saved"); setTimeout(() => say(""), 1500); }
        else say(body.error || "Could not save");
      } catch (_) { say("Could not save: check the connection"); }
      isBusy = false;
    }

    picker.addEventListener("change", () => room && save(picker.value, room.zones.map((z) => z.team)));
    let dragged = -1;
    roomNode.addEventListener("dragstart", (event) => {
      const zone = event.target.closest(".rm-zone");
      dragged = zone ? Number(zone.dataset.index) : -1;
      if (zone) { zone.classList.add("is-dragging"); event.dataTransfer.effectAllowed = "move"; event.dataTransfer.setData("text/plain", String(dragged)); }
    });
    roomNode.addEventListener("dragend", () => roomNode.querySelectorAll(".is-dragging, .is-target").forEach((n) => n.classList.remove("is-dragging", "is-target")));
    roomNode.addEventListener("dragover", (event) => {
      const zone = event.target.closest(".rm-zone");
      if (!zone || dragged < 0) return;
      event.preventDefault();
      roomNode.querySelectorAll(".is-target").forEach((n) => n.classList.remove("is-target"));
      zone.classList.add("is-target");
    });
    roomNode.addEventListener("drop", (event) => {
      const zone = event.target.closest(".rm-zone");
      if (!zone || dragged < 0 || !room) return;
      event.preventDefault();
      const target = Number(zone.dataset.index);
      if (target !== dragged) save(room.layout, ArenaRoom.swapSeats(room.zones.map((z) => z.team), dragged, target));
      dragged = -1;
    });
    load();
    setInterval(load, 3000);
  };
}
