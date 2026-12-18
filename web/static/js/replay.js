/* The round page's replay: a finished match played back in the same map as /live (minimap.js + fullview.js:
   same sprites, colours, names, chips, tooltips, framing and legend), with a game-time slider, play/pause,
   1x / 4x / 16x, and the kill feed, team numbers and fights in step with the time.

   Data: GET /api/rounds/<n>/replay (web/match_replay.py): frames every 5 game seconds, unit tracks as
   steps in whole metres. Between two frames a unit glides in a straight line, so playback is smooth.

   ArenaReplay.mount(element, {round, tournament, teams}) builds it; `teams` are the round view's team rows
   (for the cards' kills and who went out when). The pure parts are exported for tests (node). */
(function (root) {
  const SPEEDS = [1, 4, 16];
  const DEFAULT_SPEED = 16;
  const FEED_ROWS = 4;
  const FIGHT_SHOW_S = 25; // a fight ring stays this long after its last death, fading
  const MILITARY = ["infantry", "cavalry", "siege", "ship"];

  // ---- pure ---------------------------------------------------------------------------------------

  /** Absolute positions from the delta-coded tracks: [{team, type, first, xs: Int32Array, zs}]. */
  function decodeTracks(rows) {
    return (rows || []).map((row) => {
      const count = Math.max(0, (row.length - 3) / 2);
      const xs = new Int32Array(count), zs = new Int32Array(count);
      let x = 0, z = 0;
      for (let i = 0; i < count; i++) {
        x = i === 0 ? row[3] : x + row[3 + i * 2];
        z = i === 0 ? row[4] : z + row[4 + i * 2];
        xs[i] = x; zs[i] = z;
      }
      return { team: row[0], type: row[1], first: row[2], xs, zs };
    });
  }

  /** Where `t` falls: {frame, u}: between frame and frame+1, u in [0, 1). Past the end: the last frame. */
  function frameAt(times, t) {
    const n = (times || []).length;
    if (!n) return { frame: 0, u: 0 };
    if (t <= times[0]) return { frame: 0, u: 0 };
    if (t >= times[n - 1]) return { frame: n - 1, u: 0 };
    let low = 0, high = n - 1;
    while (high - low > 1) {
      const middle = (low + high) >> 1;
      if (times[middle] <= t) low = middle; else high = middle;
    }
    const span = times[low + 1] - times[low];
    return { frame: low, u: span > 0 ? (t - times[low]) / span : 0 };
  }

  /** A track's position at {frame, u}, or null when the unit is not on the map then. */
  function trackAt(track, at) {
    const index = at.frame - track.first;
    const count = track.xs.length;
    if (index < 0 || index >= count) return null;
    if (index === count - 1 || at.u <= 0) return [track.xs[index], track.zs[index]];
    const u = at.u;
    return [track.xs[index] + (track.xs[index + 1] - track.xs[index]) * u, track.zs[index] + (track.zs[index + 1] - track.zs[index]) * u];
  }

  /** "Rome killed 3" → 3 (0 for anything else). */
  function killCount(text) {
    const match = /\bkilled (\d+)/i.exec(String(text || ""));
    return match ? Number(match[1]) : 0;
  }

  /** Kills per team slot up to time t, from the feed. */
  function killsUntil(feed, t) {
    const out = {};
    for (const row of feed || []) {
      if (row.t > t) break;
      if (row.kind === "kill" && row.team) out[row.team] = (out[row.team] || 0) + killCount(row.text);
    }
    return out;
  }

  /** The newest `count` feed rows at or before t, newest first. */
  function feedUntil(feed, t, count) {
    const out = [];
    for (const row of feed || []) {
      if (row.t > t) break;
      out.push(row);
    }
    return out.slice(-count).reverse();
  }

  /** Fights going on at t (or that ended under FIGHT_SHOW_S ago), with a 0..1 strength for the ring. */
  function activeFights(fights, t) {
    const out = [];
    for (const fight of fights || []) {
      if (fight.t - 5 > t) continue;
      const since = t - fight.t_last;
      if (since > FIGHT_SHOW_S) continue;
      out.push({ fight, strength: since <= 0 ? 1 : 1 - since / FIGHT_SHOW_S });
    }
    return out;
  }

  /** "5 soldiers · 4 civilians · 0 kills", the words the map's team badges use. */
  function countWords(n, one, many) { return `${n} ${n === 1 ? one : many}`; }
  function countsText(soldiers, civilians, kills) {
    return [countWords(soldiers, "soldier", "soldiers"), countWords(civilians, "civilian", "civilians"), countWords(kills, "kill", "kills")].join(" · ");
  }

  /** Is this type a soldier (the same rule as /live's army count)? */
  function isMilitary(type, roleOf) {
    return MILITARY.includes(roleOf(type[0], type[1]));
  }

  /** "out" when a team was eliminated by t, "won" at the end for the winner, else "active". */
  function teamState(slot, t, eliminatedAt, winner, endT) {
    const out = eliminatedAt && eliminatedAt[slot];
    if (out != null && t >= out) return "defeated";
    if (winner && slot === winner && t >= endT - 0.5) return "won";
    return "active";
  }

  function clock(seconds) {
    const total = Math.max(0, Math.floor(Number(seconds) || 0));
    return Math.floor(total / 60) + ":" + String(total % 60).padStart(2, "0");
  }

  /** The nearest team's start to (x, z), for "near Rome". */
  function nearestStart(starts, x, z) {
    let best = null, bestD = Infinity;
    for (const start of starts || []) {
      const d = Math.hypot(start.x - x, start.z - z);
      if (d < bestD) { best = start; bestD = d; }
    }
    return best;
  }

  /** The snapshot minimap.js draws at game time t: {t, map, teams:[{player, team, name, color, state, units, buildings}]}. */
  function snapAt(model, t, roleOf) {
    const at = frameAt(model.times, t);
    const teams = model.teams.map((team) => ({
      player: team.player, team: team.slot, slug: team.slot, name: team.name, color: team.color,
      state: teamState(team.slot, t, model.eliminatedAt, model.winner, model.endT),
      units: [], buildings: [], force: { infantry: 0, civilians: 0 },
    }));
    for (const track of model.tracks) {
      const position = trackAt(track, at);
      if (!position) continue;
      const type = model.types[track.type] || ["unit", []];
      const team = teams[track.team];
      if (!team) continue;
      team.units.push({ kind: type[0], cls: type[1], x: position[0], z: position[1] });
      const role = roleOf(type[0], type[1]);
      if (role === "civilian") team.force.civilians++;
      else if (role === "infantry") team.force.infantry++;
    }
    for (const building of model.buildings) {
      if (at.frame < building[2] || at.frame > building[3]) continue;
      const team = teams[building[0]];
      const type = model.types[building[1]] || ["house", []];
      if (team) team.buildings.push({ kind: type[0], cls: type[1], x: building[4], z: building[5] });
    }
    return { t, step: at.frame, map: { size: model.size, scenery: sceneryAt(model, at.frame) }, teams, status: t >= model.endT - 0.5 ? "ended" : "running" };
  }

  /** The resource nodes still standing at a frame (cached per frame: trees change slowly). */
  function sceneryAt(model, frame) {
    if (model._sceneryFrame === frame) return model._scenery;
    const kinds = model.scenery.kinds || [];
    model._scenery = (model.scenery.nodes || []).filter((node) => node[3] < 0 || frame < node[3])
      .map((node) => ({ k: kinds[node[0]], x: node[1], z: node[2] }));
    model._sceneryFrame = frame;
    return model._scenery;
  }

  /** The playback model from the API payload (+ the round view's team rows). */
  function buildModel(payload, roundTeams) {
    const eliminatedAt = {};
    for (const team of roundTeams || []) if (team.eliminated_t != null) eliminatedAt[team.slot] = Number(team.eliminated_t);
    const times = payload.times || [];
    const endT = Math.max(Number(payload.duration_s) || 0, times.length ? times[times.length - 1] : 0);
    const tracks = decodeTracks(payload.units);
    // Where each team started: its first civic centre (else its first unit), for "near Rome".
    const starts = (payload.teams || []).map((team, index) => {
      const cc = (payload.buildings || []).find((b) => b[0] === index && ((payload.types || [])[b[1]] || [])[0] === "civic_centre");
      const unit = tracks.find((track) => track.team === index);
      const x = cc ? cc[4] : unit ? unit.xs[0] : null, z = cc ? cc[5] : unit ? unit.zs[0] : null;
      return x == null ? null : { slot: team.slot, name: team.name, color: team.color, x, z };
    }).filter(Boolean);
    return {
      times, endT, tracks, starts, eliminatedAt,
      size: Number(payload.size) || 1024,
      teams: payload.teams || [], types: payload.types || [], buildings: payload.buildings || [],
      scenery: payload.scenery || { kinds: [], nodes: [] },
      feed: payload.feed || [], fights: payload.fights || [], winner: payload.winner || null,
    };
  }

  /** Each team's sparkline rows [t, pop, army] up to t, one per frame (for the full view's cards). */
  function seriesUntil(model, t, roleOf) {
    if (!model._counts) {
      // Units per team per frame, counted once.
      const frames = model.times.length, teams = model.teams.length;
      const pop = Array.from({ length: teams }, () => new Int32Array(frames));
      const army = Array.from({ length: teams }, () => new Int32Array(frames));
      for (const track of model.tracks) {
        const soldier = isMilitary(model.types[track.type] || ["unit", []], roleOf);
        for (let i = 0; i < track.xs.length; i++) {
          const frame = track.first + i;
          if (frame >= frames || !pop[track.team]) continue;
          pop[track.team][frame]++;
          if (soldier) army[track.team][frame]++;
        }
      }
      model._counts = { pop, army };
    }
    const last = frameAt(model.times, t).frame;
    const step = Math.max(1, Math.ceil((last + 1) / 60)); // at most ~60 points a sparkline
    const out = { teams: {} };
    model.teams.forEach((team, index) => {
      const points = [];
      for (let frame = 0; frame <= last; frame += step) points.push([model.times[frame], model._counts.pop[index][frame], model._counts.army[index][frame]]);
      const eliminated = model.eliminatedAt[team.slot];
      out.teams[team.slot] = { points, out_at: eliminated != null && t >= eliminated ? eliminated : null };
    });
    return out;
  }

  const api = { countsText, decodeTracks, frameAt, trackAt, killCount, killsUntil, feedUntil, activeFights, teamState, snapAt, buildModel, seriesUntil, nearestStart, clock, SPEEDS, DEFAULT_SPEED };
  if (typeof module === "object" && module.exports) module.exports = api;
  if (typeof window === "undefined" || typeof document === "undefined") return;

  // ---- in the browser ---------------------------------------------------------------------------------

  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  let mounted = null;

  function shell(round) {
    return `<div class="card replay" id="rpl">
      <h2>Replay <span class="secondary">the whole match, every team, in the live map</span></h2>
      <div class="rpl-stage">
        <div class="mapwrap rpl-map">
          <canvas class="map" id="rpl-canvas" aria-label="Replay of round ${esc(round)}. Scroll or pinch to zoom, drag to pan."></canvas>
          <ol class="killfeed rpl-feed" id="rpl-feed" aria-label="Kill feed at this moment" aria-live="off"></ol>
          <div class="map-tools" aria-label="Map zoom">
            <button type="button" data-zoom="in" title="Zoom in">+</button>
            <button type="button" data-zoom="out" title="Zoom out">−</button>
            <button type="button" data-zoom="fit" title="Whole mainland">⛶</button>
          </div>
          <div class="rpl-controls" role="group" aria-label="Replay controls">
            <button type="button" class="rpl-play" id="rpl-play" aria-label="Play" title="Play (space)">
              <svg viewBox="0 0 16 16" aria-hidden="true"><path class="rpl-ico-play" d="M4 2.5v11l9-5.5z"/><path class="rpl-ico-pause" d="M3.5 2.5h3v11h-3zm6 0h3v11h-3z"/></svg>
            </button>
            <span class="rpl-clock" id="rpl-clock">0:00</span>
            <div class="rpl-track">
              <div class="rpl-ticks" id="rpl-ticks" aria-hidden="true"></div>
              <input type="range" id="rpl-slider" min="0" max="1" step="1" value="0" aria-label="Game time">
            </div>
            <span class="rpl-end" id="rpl-end">0:00</span>
            <div class="rpl-speeds" role="radiogroup" aria-label="Speed">${SPEEDS.map((speed) =>
              `<button type="button" role="radio" data-speed="${speed}" aria-checked="${speed === DEFAULT_SPEED}">${speed}×</button>`).join("")}</div>
          </div>
          <ul class="legend" id="rpl-legend" aria-label="Map legend"></ul>
        </div>
        <aside class="rpl-side">
          <div class="rpl-feed-home" id="rpl-feed-home"></div>
          <h3>At <span id="rpl-at">0:00</span></h3>
          <ol class="rpl-teams" id="rpl-teams" aria-label="Teams at this moment"></ol>
          <h3>Fights <span class="secondary" id="rpl-fight-count"></span></h3>
          <ol class="rpl-fights" id="rpl-fights" aria-label="Fights: click one to jump there"></ol>
        </aside>
      </div>
    </div>`;
  }

  /** Build the replay inside `element`. Returns {destroy}. */
  async function mount(element, options) {
    if (!element) return null;
    if (mounted) mounted.destroy();
    const round = options.round;
    element.innerHTML = shell(round);
    const status = (text) => { element.querySelector(".rpl-stage").outerHTML = `<p class="k rpl-note">${esc(text)}</p>`; };
    let payload;
    try {
      const query = options.tournament ? "?tournament=" + encodeURIComponent(options.tournament) : "";
      const response = await fetch(`/api/rounds/${round}/replay${query}`);
      payload = await response.json().catch(() => ({}));
      if (!response.ok) { status(payload.error || "The replay is not available."); return null; }
    } catch (_) { status("The replay could not be loaded. Reload the page to try again."); return null; }
    if (!(payload.times || []).length) { status("This match has no recorded positions to replay."); return null; }

    const roleOf = root.roleOf || (() => "infantry");
    const model = buildModel(payload, options.teams);
    const $ = (id) => document.getElementById(id);
    const slider = $("rpl-slider"), play = $("rpl-play");
    slider.max = String(Math.ceil(model.endT));
    $("rpl-end").textContent = clock(model.endT);

    let t = 0, speed = DEFAULT_SPEED, playing = false, lastNow = 0, snap = snapAt(model, 0, roleOf), dirtyPanel = true;
    const teamRows = Object.fromEntries((options.teams || []).map((row) => [row.slot, row]));

    function setTime(next, fromSlider) {
      t = Math.max(0, Math.min(model.endT, next));
      snap = snapAt(model, t, roleOf);
      if (!fromSlider) slider.value = String(Math.floor(t));
      $("rpl-clock").textContent = clock(t);
      dirtyPanel = true;
    }
    function setPlaying(on) {
      if (on && t >= model.endT - 0.5) setTime(0);
      playing = on;
      lastNow = performance.now();
      play.classList.toggle("on", on);
      play.setAttribute("aria-label", on ? "Pause" : "Play");
      play.title = on ? "Pause (space)" : "Play (space)";
    }

    // Fights as rings on the map (under the names), pulsing while units fall.
    function overlay(cx, fit, width, height, drawn) {
      const now = drawn ? drawn.t : t;
      for (const { fight, strength } of activeFights(model.fights, now)) {
        const [sx, sy] = root.screenXY(fit, fight.x, fight.z);
        if (sx < -60 || sy < -60 || sx > width + 60 || sy > height + 60) continue;
        const radius = Math.max(10, Math.min(60, (8 + 4 * Math.sqrt(fight.deaths)) * Math.max(0.6, fit.scale)));
        const pulse = now <= fight.t_last ? 0.75 + 0.25 * Math.sin(now * 3) : 1;
        cx.save();
        cx.beginPath();
        cx.ellipse(sx, sy, radius * pulse, radius * pulse * 0.55, 0, 0, Math.PI * 2);
        cx.fillStyle = `rgba(226, 75, 75, ${0.16 * strength})`;
        cx.fill();
        cx.lineWidth = 2;
        cx.strokeStyle = `rgba(255, 110, 100, ${0.85 * strength})`;
        cx.stroke();
        cx.restore();
      }
    }
    const stopLoop = root.loopMinimap("rpl-canvas", () => snap, { fog: false, frame: "map", overlay });
    const canvas = $("rpl-canvas");
    if (root.ArenaFullView) {
      root.ArenaFullView.attach({
        canvasId: "rpl-canvas", getSnap: () => snap, mode: "admin",
        data: {
          round: round + " · replay",
          standings: () => Object.fromEntries(Object.entries(teamRows).map(([slot, row]) => [slot, { ...row, rounds_won: row.round_won }])),
          series: () => seriesUntil(model, t, roleOf),
        },
      });
    }
    const camera = root.mapCamera ? root.mapCamera(canvas, () => snap) : null;
    if (root.renderLegend) root.renderLegend($("rpl-legend"), snap, { fog: false });

    // Fight marks along the slider: where the killing was, taller for bigger fights.
    const biggest = Math.max(1, ...model.fights.map((fight) => fight.deaths));
    $("rpl-ticks").innerHTML = model.fights.map((fight) =>
      `<i style="left:${(100 * fight.t / Math.max(1, model.endT)).toFixed(2)}%;height:${Math.round(30 + 70 * Math.sqrt(fight.deaths / biggest))}%"></i>`).join("");

    // The fights list: newest first up to now, click to jump there.
    const fightRows = model.fights.map((fight, index) => {
      const near = nearestStart(model.starts, fight.x, fight.z);
      const names = Object.fromEntries(model.teams.map((team) => [team.slot, team]));
      const losses = Object.entries(fight.losses || {}).sort((a, b) => b[1] - a[1])
        .map(([slot, n]) => `<span class="kf-name" style="--team:${esc((names[slot] || {}).color || "#888")}">${esc((names[slot] || {}).name || slot)}</span> ${n}`).join(", ");
      return { fight, html: `<li><button type="button" data-fight="${index}"><time>${clock(fight.t)}</time><span><b>${fight.deaths} fell</b>${near ? " near " + esc(near.name) : ""}<small>lost: ${losses}</small></span></button></li>` };
    });
    $("rpl-fight-count").textContent = model.fights.length ? `${model.fights.length} in this match` : "none recorded";
    $("rpl-fights").addEventListener("click", (event) => {
      const button = event.target.closest("[data-fight]");
      if (!button) return;
      const fight = model.fights[Number(button.dataset.fight)];
      setTime(Math.max(0, fight.t - 8));
      if (camera) camera.flyTo(fight.x, fight.z, 3.2);
      setPlaying(true);
    });

    function paintPanel() {
      dirtyPanel = false;
      $("rpl-at").textContent = clock(t);
      // The kill feed, as on /live.
      if (root.paintKillfeed) {
        root.paintKillfeed($("rpl-feed"), {
          teams: snap.teams, feed: feedUntil(model.feed, t, FEED_ROWS).filter((row) => row.kind !== "milestone"),
          standings: snap.teams.filter((team) => team.state === "won"),
        });
      }
      const kills = killsUntil(model.feed, t);
      $("rpl-teams").innerHTML = snap.teams.map((team) => {
        const out = team.state === "defeated";
        const army = team.units.filter((unit) => MILITARY.includes(roleOf(unit.kind, unit.cls))).length;
        return `<li class="${out ? "out" : ""}${team.state === "won" ? " won" : ""}"><i style="background:${esc(team.color)}"></i>` +
          `<b>${esc(team.name)}</b>` +
          (out ? `<small>out</small>` : team.state === "won" ? `<small class="ok">won</small>` : "") +
          `<span class="rpl-counts">${countsText(army, team.force.civilians, kills[team.slug] || 0)}</span></li>`;
      }).join("");
      const upToNow = fightRows.filter((row) => row.fight.t <= t + 0.5);
      const html = upToNow.slice(-30).reverse().map((row) => row.html).join("") ||
        `<li class="k">${model.fights.length ? "The first fight is at " + clock(model.fights[0].t) + "." : "No fights in this match."}</li>`;
      const box = $("rpl-fights");
      if (box.dataset.sig !== html) { box.innerHTML = html; box.dataset.sig = html; }
    }

    slider.addEventListener("input", () => setTime(Number(slider.value), true));
    play.addEventListener("click", () => setPlaying(!playing));
    element.querySelectorAll("[data-speed]").forEach((button) => button.addEventListener("click", () => {
      speed = Number(button.dataset.speed);
      element.querySelectorAll("[data-speed]").forEach((other) => other.setAttribute("aria-checked", String(other === button)));
    }));
    const wrap = element.querySelector(".rpl-map");
    // The kill feed sits beside the map (never over a team's name); in full view it moves onto the map.
    const feedEl = $("rpl-feed"), feedHome = $("rpl-feed-home");
    function placeFeed() {
      const target = wrap.classList.contains("fv-on") ? wrap : feedHome;
      if (feedEl.parentElement !== target) target.appendChild(feedEl);
    }
    placeFeed();
    const feedObserver = new MutationObserver(placeFeed);
    feedObserver.observe(wrap, { attributes: true, attributeFilter: ["class"] });
    function onKey(event) {
      if (event.key !== " " || event.ctrlKey || event.metaKey || event.altKey) return;
      const tag = String((event.target && event.target.tagName) || "").toLowerCase();
      if (["input", "textarea", "select", "button"].includes(tag) && event.target !== slider) return;
      if (!wrap.matches(":hover") && !wrap.classList.contains("fv-on") && event.target !== slider) return;
      event.preventDefault();
      setPlaying(!playing);
    }
    document.addEventListener("keydown", onKey);

    let raf = 0, alive = true, lastPaint = 0;
    function tick(now) {
      if (!alive) return;
      if (playing) {
        const step = Math.min(0.25, (now - lastNow) / 1000) * speed;
        lastNow = now;
        setTime(t + step);
        if (t >= model.endT) setPlaying(false);
      }
      if (dirtyPanel && now - lastPaint > 200) { lastPaint = now; paintPanel(); }
      raf = requestAnimationFrame(tick);
    }
    setTime(0);
    paintPanel();
    raf = requestAnimationFrame(tick);
    document.body.dataset.replayReady = "1";
    mounted = {
      destroy() {
        alive = false;
        cancelAnimationFrame(raf);
        if (typeof stopLoop === "function") stopLoop();
        document.removeEventListener("keydown", onKey);
        feedObserver.disconnect();
        mounted = null;
      },
      seek: setTime, play: () => setPlaying(true), pause: () => setPlaying(false), model,
    };
    root.arenaReplay = mounted; // for tests and the console
    return mounted;
  }

  root.ArenaReplay = Object.assign(api, { mount });
})(typeof window !== "undefined" ? window : globalThis);
