/* The map's full view and tooltips (admin page, /live, /team/<slug>): one component.

   - "Full view" (button or F) makes the map fill the window: panels hidden, a slim bar with the
     round, the clock, "Fit map" and "Exit" (Esc). The browser's own fullscreen is asked for only
     when the button is clicked, never by itself.
   - Desktop: wheel zoom at the cursor and drag to pan (minimap.js), + / - and the arrow keys,
     double-click a team's name to fly to its civic centre, a team list at the side.
   - Hover (tap on a phone) a team's name, civic centre or unit: a card with its state, population,
     army, the four main metrics, resources gathered and sparklines of this match.
   - /team/<slug>: fog rules. The map is already that team's view; a rival's card shows only its
     name and colour while the match plays.

   The pure parts (key bindings, tooltip model, sparklines, hit-testing) are exported for tests. */
(function (root) {
  const KEYS = {
    f: "toggle", F: "toggle", Escape: "exit",
    "+": "zoom-in", "=": "zoom-in", "-": "zoom-out", _: "zoom-out",
    ArrowLeft: "pan-left", ArrowRight: "pan-right", ArrowUp: "pan-up", ArrowDown: "pan-down",
    "0": "fit", Home: "fit",
  };
  const PAN_STEP_PX = 120;
  const ZOOM_STEP = 1.35;
  const HOVER_MS = 50; // hit-test at most 20 times a second
  const MILITARY = ["infantry", "cavalry", "siege", "ship"];

  /** What a key press does, or "" when it is not ours (typing in a field, a modifier held, F outside the full view's page). */
  function keyAction(event, isFull) {
    if (!event || event.ctrlKey || event.metaKey || event.altKey) return "";
    const tag = String((event.target && event.target.tagName) || "").toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select" || (event.target && event.target.isContentEditable)) return "";
    const action = KEYS[event.key] || "";
    if (action === "exit" && !isFull) return "";
    return action;
  }

  function clock(seconds) {
    const total = Math.max(0, Math.floor(Number(seconds) || 0));
    return Math.floor(total / 60) + ":" + String(total % 60).padStart(2, "0");
  }

  /** "alive", or "out at mm:ss" (or just "out" when the time is not known). */
  function stateText(state, outAt) {
    const s = String(state || "active").toLowerCase();
    if (s === "won") return "won";
    if (s === "defeated" || s === "out" || s === "eliminated") return outAt == null ? "out" : "out at " + clock(outAt);
    return "alive";
  }

  /** The status badge from the tournament stage: during a match "live" (or the connection's trouble),
      "review" between matches, "finished" after the last; otherwise the connection's own state. */
  function badgeFor(stage, connection) {
    if (stage === "review" || stage === "countdown") return "review";
    if (stage === "finished") return "finished";
    if (stage === "match") return connection === "offline" || connection === "reconnecting" ? connection : "live";
    return connection || "";
  }

  const EMPTY_PANEL = "Appears when the next match starts.";

  /** The /live header: ONE pill that says the stage (Live / Review / Finished), the status badge only for
      connection trouble (reconnecting / offline / stale), and the clock text (null hides it: a finished
      tournament keeps the final round's time if a snapshot has one). Pure. */
  function liveHeader(stage, gameSeconds, connection) {
    const t = Number(gameSeconds) || 0;
    const trouble = connection === "reconnecting" || connection === "offline" || connection === "stale";
    if (stage === "finished") return { pill: "Finished", tone: "finished", badge: false, clock: t > 0 ? clock(t) : null };
    if (stage === "review" || stage === "countdown") return { pill: "Review", tone: "review", badge: trouble, clock: clock(t) };
    if (stage === "match") return { pill: "Live", tone: "live", badge: trouble, clock: clock(t) };
    // Stage not known yet (or no tournament): the connection's own badge says what is going on.
    return { pill: "Live", tone: "live", badge: !!connection && connection !== "live", clock: clock(t) };
  }

  /** Has the match on the map ended? The tournament stage decides when known (the snapshot can be wrong). */
  function matchOver(stage, snapshotSaysEnded) {
    if (stage === "match") return false;
    if (stage === "review" || stage === "finished") return true;
    return !!snapshotSaysEnded;
  }

  /** The polyline points of a sparkline: values spread over `width`, scaled into `height` (0 at the bottom). */
  function sparkPoints(values, width, height) {
    const numbers = (values || []).map((v) => Number(v) || 0);
    if (!numbers.length) return "";
    const top = Math.max(1, ...numbers);
    const step = numbers.length > 1 ? width / (numbers.length - 1) : 0;
    return numbers.map((v, i) => {
      const x = numbers.length > 1 ? i * step : width / 2;
      const y = height - (v / top) * (height - 2) - 1;
      return x.toFixed(1) + "," + y.toFixed(1);
    }).join(" ");
  }

  /** The three curves of a team from `/api/live/series` rows `[t, pop, army, gathered]`. */
  function sparkData(seriesTeam) {
    const rows = (seriesTeam && seriesTeam.points) || [];
    return {
      pop: rows.map((row) => row[1]),
      army: rows.map((row) => row[2]),
      gathered: rows.some((row) => row[3] != null) ? rows.map((row) => row[3]) : [],
    };
  }

  function armyOf(units, roleOf) {
    return (units || []).filter((u) => MILITARY.includes(roleOf(u.kind, u.cls))).length;
  }

  function prettyKind(kind) {
    // "support_civilian" → "Civilian", "infantry_spearman_b" → "Infantry Spearman" (no rank suffix, no "support").
    return String(kind || "unit").replace(/^.*\//, "").replace(/^support_/, "").replace(/_[bae]$/, "")
      .replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
  }

  /** Everything the card shows, from plain data. `team`: {player, slug, name, color, state, pop, army}
      (pop/army null when hidden); `standing`: the tournament row; `series`: this team's `/api/live/series`
      entry; `viewer`: {mode: "admin"|"live"|"team", slug, ended}; `unit`: {kind} when hovering one. */
  function tooltipModel(team, standing, series, viewer, unit) {
    const view = viewer || {};
    const isRivalDuringMatch = view.mode === "team" && team.slug !== view.slug && !view.ended;
    const model = {
      name: team.name || team.slug || "Team",
      color: team.color || "#888",
      state: isRivalDuringMatch ? "" : stateText(team.state, series && series.out_at),
      unit: unit ? prettyKind(unit.kind) : "",
      hidden: isRivalDuringMatch,
      now: [],
      metrics: [],
      gathered: null,
      sparks: [],
    };
    if (isRivalDuringMatch) return model;
    model.now = [["Population", team.pop], ["Army", team.army]].filter(([, v]) => v != null);
    const row = standing || {};
    const value = (v) => (v == null ? "–" : v);
    model.metrics = [
      ["Infantry kills", value(row.infantry_killed)],
      ["Civilian kills", value(row.civilians_killed)],
      ["Civic centres destroyed", value(row.civic_centres_destroyed)],
      ["Rounds won", value(row.rounds_won)],
    ];
    const curves = sparkData(series);
    const last = curves.gathered.length ? curves.gathered[curves.gathered.length - 1] : null;
    model.gathered = last;
    model.sparks = [["Population", curves.pop], ["Army", curves.army], ["Gathered", curves.gathered]].filter(([, v]) => v.length > 1);
    return model;
  }

  /** What is under (x, y) in a frame's hits: a team name, then a civic centre, then the nearest unit. */
  function hitAt(hits, x, y) {
    if (!hits) return null;
    for (const n of hits.names || []) {
      if (x >= n.x && x <= n.x + n.w && y >= n.y && y <= n.y + n.h) return { kind: "name", player: n.player, wx: n.wx, wz: n.wz };
    }
    let best = null, bestD = Infinity;
    for (const c of hits.civics || []) {
      const d = Math.hypot(c.x - x, c.y - y);
      if (d <= c.r && d < bestD) { best = { kind: "civic", player: c.player, wx: c.wx, wz: c.wz }; bestD = d; }
    }
    if (best) return best;
    for (const u of hits.units || []) {
      const d = Math.hypot(u.x - x, u.y - y);
      if (d <= u.r && d < bestD) { best = { kind: "unit", player: u.player, unit: { kind: u.kind, role: u.role } }; bestD = d; }
    }
    return best;
  }

  function esc(text) {
    return String(text == null ? "" : text).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  function cardHtml(model) {
    const spark = ([label, values]) =>
      `<div class="fv-spark"><span>${esc(label)}</span><svg viewBox="0 0 90 22" preserveAspectRatio="none" aria-hidden="true">` +
      `<polyline points="${sparkPoints(values, 90, 22)}" fill="none" stroke="${esc(model.color)}" stroke-width="1.6"/></svg></div>`;
    const pair = ([label, v]) => `<div><span>${esc(label)}</span><b>${esc(v)}</b></div>`;
    return `<div class="fv-card-head"><i style="background:${esc(model.color)}"></i><b>${esc(model.name)}</b>` +
      (model.state ? `<span class="fv-state ${model.state === "alive" || model.state === "won" ? "ok" : "out"}">${esc(model.state)}</span>` : "") + `</div>` +
      (model.unit ? `<div class="fv-unit">${esc(model.unit)}</div>` : "") +
      (model.hidden ? `<p class="fv-note">Rivals' numbers show when the match ends.</p>` :
        (model.now.length ? `<div class="fv-grid">${model.now.map(pair).join("")}</div>` : "") +
        `<div class="fv-grid">${model.metrics.map(pair).join("")}</div>` +
        (model.gathered != null ? `<div class="fv-grid one">${pair(["Resources gathered", model.gathered])}</div>` : "") +
        (model.sparks.length ? `<div class="fv-sparks">${model.sparks.map(spark).join("")}</div>` : ""));
  }

  const api = { keyAction, stateText, sparkPoints, sparkData, tooltipModel, hitAt, cardHtml, clock, badgeFor, matchOver, liveHeader, EMPTY_PANEL, KEYS };
  if (typeof module === "object" && module.exports) module.exports = api;
  if (typeof window === "undefined" || typeof document === "undefined") return;
  root.ArenaFullView = api;

  /** Paint the /live header from the tournament stage (root.liveStage) and the snapshot's game time. */
  function paintLiveHeader(doc, snap) {
    const pill = doc.getElementById("livepill");
    if (!pill) return;
    const seconds = snap && root.gameTime ? root.gameTime(snap) : 0;
    const head = liveHeader(root.liveStage, seconds, root.lastLiveState || "");
    pill.textContent = head.pill;
    for (const tone of ["live", "review", "finished"]) pill.classList.toggle("tone-" + tone, head.tone === tone);
    const badge = doc.getElementById("live");
    if (badge) badge.hidden = !head.badge;
    const clockEl = doc.getElementById("clock");
    if (clockEl) { clockEl.hidden = head.clock == null; if (head.clock != null) clockEl.textContent = head.clock; }
    const match = doc.getElementById("match");
    if (match) match.hidden = !match.textContent.trim();
  }
  api.paintLiveHeader = paintLiveHeader;

  // ---- in the browser ---------------------------------------------------------------------------

  /** Attach the full view to a map canvas. `mode`: "admin" | "live" | "team"; `slug` for team pages. */
  function attach(options) {
    const cv = document.getElementById(options.canvasId || "map");
    if (!cv || cv._fullView) return;
    cv._fullView = true;
    const getSnap = options.getSnap;
    const mode = options.mode || "live";
    const slug = options.slug || "";
    const wrap = cv.closest(".mapwrap") || cv.parentElement;
    const camera = root.mapCamera(cv, getSnap);
    const roleOf = root.roleOf || (() => "infantry");
    let isFull = false;
    let standings = {};
    let series = { teams: {} };
    let round = null;

    // Controls: the Full view button on the map, and the bar, list and card used in full view.
    const button = document.createElement("button");
    button.type = "button";
    button.className = "fv-open";
    button.title = "Full view (F)";
    button.textContent = "Full view";
    wrap.appendChild(button);

    const bar = document.createElement("div");
    bar.className = "fv-bar";
    bar.innerHTML = `<b class="fv-title">Arena</b><span class="fv-round"></span><span class="fv-clock"></span>` +
      `<span class="fv-help">Wheel: zoom · drag: pan · + − ← → ↑ ↓ · double-click a name</span>` +
      `<button type="button" class="fv-fit" title="Fit map (0)">Fit map</button>` +
      `<button type="button" class="fv-exit" title="Exit (Esc)">Exit ✕</button>`;
    wrap.appendChild(bar);

    const list = document.createElement("ol");
    list.className = "fv-teams";
    list.setAttribute("aria-label", "Teams");
    wrap.appendChild(list);

    // What the two numbers under each team's name are.
    const chips = document.createElement("div");
    chips.className = "fv-chips";
    chips.innerHTML = `<span><i class="team"></i>infantry</span><span><i class="civ"></i>civilians</span>`;
    wrap.appendChild(chips);

    const card = document.createElement("div");
    card.className = "fv-card";
    card.hidden = true;
    card.setAttribute("role", "tooltip");
    wrap.appendChild(card);

    // ---- data -------------------------------------------------------------------------------
    function teamsNow() {
      const snap = getSnap() || {};
      if (snap.teams) {
        return snap.teams.map((t) => ({
          player: t.player, slug: t.team || t.slug, name: t.name, color: t.color, state: t.state,
          pop: t.pop != null ? t.pop : (t.units || []).length, army: armyOf(t.units, roleOf),
          civic: (t.buildings || []).find((b) => roleOf(b.kind, b.cls) === "civic"),
        }));
      }
      const me = snap.me || {};
      return (snap.scoreboard || []).map((row) => {
        const own = Number(row.player) === Number(me.player);
        return {
          player: row.player, slug: row.team, name: row.name, color: row.color,
          state: row.state, pop: own ? me.pop : null, army: own ? armyOf(snap.units, roleOf) : null,
          civic: own ? (snap.buildings || []).find((b) => roleOf(b.kind, b.cls) === "civic") : null,
        };
      });
    }
    let stage = null;
    function isEnded() {
      const snap = getSnap();
      return matchOver(stage, !!(snap && root.matchEnded && root.matchEnded(snap)));
    }
    function viewer() {
      return { mode, slug, ended: isEnded() };
    }
    // A page with its own data (the round replay) passes `data: {standings(), series(), round}`: no fetches.
    const external = options.data || null;
    async function refreshStandings() {
      if (external) {
        standings = external.standings ? external.standings() || {} : {};
        round = external.round || null;
        return;
      }
      try {
        const r = await fetch("/api/public/tournament");
        if (!r.ok) return;
        const d = await r.json();
        standings = Object.fromEntries((d.standings || []).map((row) => [row.slot || "", row]));
        round = (d.tournament || {}).round || null;
        stage = (d.tournament || {}).stage || null;
        if (mode === "live" && root.setLive) {
          root.liveStage = stage;
          root.setLive(root.lastLiveState || "");
          paintLiveHeader(document, getSnap());
        }
      } catch (_) { /* keep the last */ }
    }
    async function refreshSeries() {
      if (external) { series = (external.series && external.series()) || { teams: {} }; return; }
      try {
        const own = mode === "team" && !isEnded() ? "?team=" + encodeURIComponent(slug) : "";
        const r = await fetch("/api/live/series" + own);
        if (r.ok) series = await r.json();
      } catch (_) { /* keep the last */ }
    }

    // ---- the card ---------------------------------------------------------------------------
    let shown = null; // {player, unit} the card is about
    let cardMarkup = "";
    function teamByPlayer(player) {
      return teamsNow().find((t) => Number(t.player) === Number(player));
    }
    function paintCard() {
      if (!shown) return;
      const team = teamByPlayer(shown.player);
      if (!team) { hideCard(); return; }
      const model = tooltipModel(team, standings[team.slug], (series.teams || {})[team.slug], viewer(), shown.unit);
      const markup = cardHtml(model);
      if (markup !== cardMarkup) { card.innerHTML = markup; cardMarkup = markup; } // no repaint when nothing changed
    }
    function placeCard(x, y) {
      const box = wrap.getBoundingClientRect();
      const w = card.offsetWidth || 240, h = card.offsetHeight || 180;
      const left = Math.min(box.width - w - 8, Math.max(8, x + 16));
      const top = y + 16 + h > box.height - 8 ? Math.max(8, y - h - 12) : y + 16;
      card.style.transform = `translate(${Math.round(left)}px, ${Math.round(top)}px)`;
    }
    function showCard(hit, x, y) {
      const same = shown && hit && shown.player === hit.player && (shown.unit || {}).kind === (hit.unit || {}).kind;
      shown = { player: hit.player, unit: hit.unit || null };
      if (!same) paintCard();
      card.hidden = false;
      placeCard(x, y);
    }
    function hideCard() {
      shown = null;
      card.hidden = true;
    }

    // Hover: hit-test at most every HOVER_MS, against what the last frame drew.
    let pending = null, lastTest = 0, timer = 0;
    function test() {
      timer = 0;
      lastTest = performance.now();
      if (!pending) return;
      const { x, y } = pending;
      const hit = hitAt(cv._arenaHits, x, y);
      cv.classList.toggle("fv-pointing", !!hit);
      if (hit) showCard(hit, x, y); else hideCard();
    }
    cv.addEventListener("pointermove", (e) => {
      if (e.pointerType === "touch" || e.buttons) return;
      const r = cv.getBoundingClientRect();
      pending = { x: e.clientX - r.left, y: e.clientY - r.top };
      if (timer) return;
      const wait = Math.max(0, HOVER_MS - (performance.now() - lastTest));
      timer = setTimeout(test, wait);
    });
    // The map moved under a still pointer (wheel, keys, a fly): test again once the new frame is drawn.
    function retestSoon() {
      if (!pending || timer) return;
      timer = setTimeout(test, 320);
    }
    cv.addEventListener("wheel", retestSoon, { passive: true });
    cv.addEventListener("pointerleave", (e) => {
      if (e.pointerType === "touch") return; // a finger lifting also "leaves": keep the tapped card
      pending = null;
      hideCard();
    });
    // Phones: a tap on a team shows the same card; a tap elsewhere closes it.
    let down = null;
    cv.addEventListener("pointerdown", (e) => { down = { x: e.clientX, y: e.clientY, at: performance.now() }; });
    cv.addEventListener("pointerup", (e) => {
      if (e.pointerType !== "touch" || !down) return;
      const moved = Math.hypot(e.clientX - down.x, e.clientY - down.y);
      if (moved > 8 || performance.now() - down.at > 400) return;
      const r = cv.getBoundingClientRect();
      const x = e.clientX - r.left, y = e.clientY - r.top;
      const hit = hitAt(cv._arenaHits, x, y);
      if (hit) showCard(hit, x, y); else hideCard();
    });
    // Double-click a team's name (or civic centre): fly there instead of the usual zoom.
    wrap.addEventListener("dblclick", (e) => {
      if (e.target !== cv) return;
      const r = cv.getBoundingClientRect();
      const hit = hitAt(cv._arenaHits, e.clientX - r.left, e.clientY - r.top);
      if (!hit || (hit.kind !== "name" && hit.kind !== "civic")) return;
      e.preventDefault();
      e.stopPropagation();
      camera.flyTo(hit.wx, hit.wz, 4);
    }, true);

    // ---- the team list ------------------------------------------------------------------------
    let listMarkup = "";
    function paintList() {
      const teams = teamsNow();
      const markup = teams.map((t) => {
        const series_ = (series.teams || {})[t.slug];
        const hiddenState = mode === "team" && t.slug !== slug && !isEnded();
        const state = hiddenState ? "" : stateText(t.state, series_ && series_.out_at);
        const canFly = !!(t.civic || ((cv._arenaHits || {}).names || []).find((n) => Number(n.player) === Number(t.player)));
        return `<li><button type="button" data-player="${esc(t.player)}" ${canFly ? "" : "disabled"}>` +
          `<i style="background:${esc(t.color)}"></i><span>${esc(t.name)}</span>` +
          (state ? `<small class="${state === "alive" || state === "won" ? "ok" : "out"}">${esc(state)}</small>` : "") + `</button></li>`;
      }).join("");
      if (markup !== listMarkup) { list.innerHTML = markup; listMarkup = markup; }
    }
    list.addEventListener("click", (e) => {
      hideCard();
      const target = e.target.closest("button[data-player]");
      if (!target) return;
      const team = teamByPlayer(target.dataset.player);
      const name = ((cv._arenaHits || {}).names || []).find((n) => Number(n.player) === Number(target.dataset.player));
      const at = team && team.civic ? [team.civic.x, team.civic.z] : name ? [name.wx, name.wz] : null;
      if (at) camera.flyTo(at[0], at[1], 4);
    });

    // ---- full view on and off ---------------------------------------------------------------
    function paintBar() {
      const snap = getSnap();
      const roundText = round ? "Round " + round : "";
      bar.querySelector(".fv-round").textContent = roundText;
      bar.querySelector(".fv-clock").textContent = snap ? clock(root.gameTime ? root.gameTime(snap) : snap.t) : "";
    }
    function setFull(on) {
      if (on === isFull) return;
      isFull = on;
      wrap.classList.toggle("fv-on", on);
      document.body.classList.toggle("fv-full", on);
      button.textContent = on ? "Exit full view" : "Full view";
      if (on) { paintBar(); paintList(); } else hideCard();
      if (!on && document.fullscreenElement) document.exitFullscreen().catch(() => {});
    }
    button.addEventListener("click", () => {
      if (isFull) { setFull(false); return; }
      setFull(true);
      // Only here, on a click, ask the browser for real fullscreen too.
      if (wrap.requestFullscreen && !document.fullscreenElement) wrap.requestFullscreen().catch(() => {});
    });
    bar.querySelector(".fv-exit").addEventListener("click", () => setFull(false));
    bar.querySelector(".fv-fit").addEventListener("click", () => camera.fit());
    document.addEventListener("fullscreenchange", () => { if (!document.fullscreenElement && isFull) setFull(false); });

    document.addEventListener("keydown", (e) => {
      const action = keyAction(e, isFull);
      if (!action) return;
      // Map keys work in full view, or when the pointer was last over the map.
      if (!isFull && action !== "toggle" && !wrap.matches(":hover")) return;
      e.preventDefault();
      if (action !== "toggle" && action !== "exit") retestSoon();
      if (action === "toggle") {
        if (!isFull && !wrap.getClientRects().length) return; // no map on screen (a team page between matches)
        setFull(!isFull);
      }
      else if (action === "exit") setFull(false);
      else if (action === "zoom-in") camera.zoomBy(ZOOM_STEP);
      else if (action === "zoom-out") camera.zoomBy(1 / ZOOM_STEP);
      else if (action === "fit") camera.fit();
      else if (action === "pan-left") camera.pan(PAN_STEP_PX, 0);
      else if (action === "pan-right") camera.pan(-PAN_STEP_PX, 0);
      else if (action === "pan-up") camera.pan(0, PAN_STEP_PX);
      else if (action === "pan-down") camera.pan(0, -PAN_STEP_PX);
    });

    // Light polling; the card and list repaint only when their markup changes.
    refreshStandings();
    refreshSeries();
    setInterval(refreshStandings, mode === "live" ? 5000 : 20000);
    setInterval(refreshSeries, external ? 1000 : 5000);
    setInterval(() => {
      if (shown) paintCard();
      if (isFull) { paintBar(); paintList(); }
    }, 1000);
  }

  root.ArenaFullView.attach = attach;
})(typeof window !== "undefined" ? window : globalThis);
