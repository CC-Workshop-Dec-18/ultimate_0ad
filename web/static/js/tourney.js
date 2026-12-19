/* Tournament of rounds on the team, spectator and admin pages: stage, round x/total, the countdown to
 * the next match, a link to the revealed round, the standings table, and (admin) the controls.
 * Reads GET /api/rounds and GET /api/tournament/standings with the page's key. */
(function () {
  /** The admin buttons a stage allows (round_director refuses the rest): pure, tested with node. */
  function tournamentButtons(stage, isPaused) {
    if (stage === "match") return isPaused ? ["resume", "end"] : ["pause", "end"];
    if (stage === "review") return [isPaused ? "resume" : "pause", "extend", "next", "end"];
    return ["start"];
  }
  if (typeof module === "object" && module.exports) { module.exports = { tournamentButtons }; return; }
  const box = document.getElementById("tourney");
  if (!box) return;
  const key = () => window.ARENA_KEY || "";
  const isPublic = !key();  // /standings and /spectate: no key, /api/public/tournament only
  const prefix = location.pathname.split("/").filter(Boolean)[0] || "t";
  const isAdmin = prefix === "admin";
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const num = (v) => (v == null ? "—" : Number(v).toLocaleString());
  const clock = (s) => { s = Math.max(0, Math.round(s)); return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0"); };
  // The one ranking rule (arena/team_records.RANKING_RULE); the standings payload carries it, this is the fallback.
  const RANKING_RULE = "How ranking works: rounds won, then points (each match: 8 for 1st of 8 down to 1 for last), then infantry " +
    "kills, civilian kills, civic centres destroyed. A kill counts whoever made it, units, towers or a civic centre's arrows.";
  const STAGE = { idle: "Not started", match: "Match", review: "Review", finished: "Finished" };
  let status = null, statusAt = 0, mySlot = "";
  const NEWEST_REVEALED = 3;

  box.innerHTML = `
    <h2>Tournament <span class="secondary" id="tn-round"></span></h2>
    <div class="tourney-stage"><span class="stage" id="tn-stage">…</span><span class="countdown" id="tn-count"></span><span id="tn-note" class="k"></span></div>
    <div class="tourney-links" id="tn-links"></div>
    ${isAdmin ? `<div class="tourney-admin">
      <div class="btnrow big">
        <button data-tn="start" class="acc" data-confirm="Start the tournament now?">Start tournament</button>
        <button data-tn="pause">Pause</button>
        <button data-tn="resume">Resume</button>
        <button data-tn="extend">Extend review +2 min</button>
        <button data-tn="next" data-confirm="Start the next match now?">Start next match now</button>
        <button data-tn="end" data-confirm="End the tournament?">End tournament</button>
      </div><div class="tn-msg" id="tn-msg" role="status" aria-live="polite" style="margin-top:8px;font-size:14px;min-height:1.4em"></div></div>` : ""}
    <div class="standings-wrap main-7" id="tn-wrap"><table class="standings-table" id="tn-table"></table></div>
    <p class="k scoring-rule" id="tn-rule">${RANKING_RULE}</p>
    <div class="k" id="tn-scrim"></div>`;

  function headers() { return isPublic ? {} : { "X-Team-Key": key() }; }

  function paintStatus() {
    if (!status) return;
    const t = status.tournament || {};
    const stage = t.stage || "idle";
    const el = document.getElementById("tn-stage");
    el.className = "stage " + stage;
    el.textContent = STAGE[stage] || stage;
    // A finished tournament stays on screen until the organiser starts the next one: say how far it went.
    document.getElementById("tn-round").textContent = stage === "finished" ? `· finished after round ${t.round || 0}`
      : !t.rounds_total ? "" : stage === "idle" ? `· not started · ${t.rounds_total} rounds` : `· round ${t.round || 0} of ${t.rounds_total}`;
    const left = t.review_left_s == null ? null : t.review_left_s - (Date.now() - statusAt) / 1000;
    const count = document.getElementById("tn-count");
    const note = document.getElementById("tn-note");
    if (t.is_paused) { count.textContent = ""; note.innerHTML = "<span class='paused'>Paused</span>"; }
    else if (stage === "review" && left != null) {
      count.textContent = clock(left);
      note.textContent = t.next_match_round ? `Until match ${t.next_match_round}.` : "Until the next match.";
    } else if (stage === "match") { count.textContent = ""; note.textContent = "Fog is on. Everything is revealed when the match ends."; }
    else { count.textContent = ""; note.textContent = stage === "finished" ? "Final standings below. The next tournament starts when the organiser starts it." : ""; }
    if (document.body.classList.contains("spectator")) document.body.classList.toggle("in-review", stage === "review");
    // Only the buttons this stage allows: no Start while one runs (a mis-tap on a phone), no Resume while
    // running, no Extend or Next during a match.
    const allowed = tournamentButtons(stage, !!t.is_paused);
    box.querySelectorAll("[data-tn]").forEach((button) => { button.hidden = !allowed.includes(button.getAttribute("data-tn")); });
  }

  function paintLinks() {
    const rows = (status && status.rounds) || [];
    const base = isAdmin ? "/admin/" + key() + "/rounds/" : "/rounds/";  // round pages are public; /team/<slug>/rounds does not exist
    // Short chips ("Round 6 · Persia won"); how it ended goes in the tooltip so three fit a phone row or two.
    const links = rows.filter((r) => r.is_revealed).map((r) => {
      const winner = r.winner ? esc(String(r.winner).charAt(0).toUpperCase() + String(r.winner).slice(1)) + " won" : "";
      const how = r.ended_by === "cap" ? "at the time cap (score tiebreak)" : r.ended_by === "admin" ? (r.winner ? "ended by the organiser (score tiebreak)" : "stopped by the organiser") : r.winner ? "by conquest" : "";
      return `<a href="${base}${r.round}" title="Round ${r.round}${winner ? ": " + winner : ""} ${how}">Round ${r.round}${winner ? " · " + winner : ""}</a>`;
    });
    // The newest three, then one link to every round: 20 rounds as rows pushed the controls ~1000 px down.
    const newest = links.reverse().slice(0, NEWEST_REVEALED);
    const all = links.length > NEWEST_REVEALED ? `<a class="all" href="${isAdmin ? "/admin/" + key() + "/rounds" : "/rounds"}">All ${links.length} rounds →</a>` : "";
    // One wrapped row of chips with even gaps (not a line per link).
    document.getElementById("tn-links").innerHTML = links.length ? `<span class="tn-label">Revealed</span>${newest.join("")}${all}` : "";
    const lane = (status && status.practice_lane) || {};
    const scrimCard = document.getElementById("scrim-card");
    if (scrimCard) scrimCard.hidden = lane.enabled !== true;
  }

  async function refreshStatus() {
    try {
      const r = await fetch(isPublic ? "/api/public/tournament" : "/api/rounds", { headers: headers(), cache: "no-store" });
      if (!r.ok) return;
      status = await r.json();
      if (isPublic) paintStandings(status);
      statusAt = Date.now();
      paintStatus();
      paintLinks();
    } catch (_) { /* next poll */ }
  }

  // "More columns": the wide table shows rank, team, the main metrics and points until it is opened.
  function wireColumns(wrap) {
    if (!wrap || wrap.dataset.wired) return;
    wrap.dataset.wired = "1";
    const bar = document.createElement("div");
    bar.className = "cols-bar";
    bar.innerHTML = `<button type="button" aria-expanded="false">More columns</button><span class="scroll-hint">scroll sideways for more →</span>`;
    wrap.parentNode.insertBefore(bar, wrap);
    const button = bar.querySelector("button");
    const hint = () => {
      wrap.classList.toggle("narrow", wrap.clientWidth < 560);  // a sidebar or a phone: short headers
      bar.classList.toggle("scrolls", wrap.scrollWidth > wrap.clientWidth + 2);
    };
    button.addEventListener("click", () => {
      const open = wrap.classList.toggle("all");
      button.textContent = open ? "Fewer columns" : "More columns";
      button.setAttribute("aria-expanded", String(open));
      hint();
    });
    window.addEventListener("resize", hint);
    hint();
  }

  // Before any team has finished a tournament match every row is zeros: no rank numbers then.
  const anyMatchPlayed = (rows) => (rows || []).some((row) => Number(row.matches) > 0 || Number(row.points) > 0 || Number(row.rounds_won) > 0);

  function standingsRows(rows) {
    const ranked = anyMatchPlayed(rows);
    const head = "<tr><th>#</th><th>Team</th><th title='enemy infantry killed'><span class='long'>Infantry kills</span><span class='short'>Inf</span></th><th title='enemy civilians killed'><span class='long'>Civilian kills</span><span class='short'>Civ</span></th>" +
      "<th title='enemy civic centres destroyed'><span class='long'>CCs destroyed</span><span class='short'>CC</span></th><th title='rounds won'><span class='long'>Rounds won</span><span class='short'>Won</span></th>" +
      "<th title='placement points (tiebreak)'>Pts</th><th title='matches'>M</th><th title='placements by round'>Places</th>" +
      "<th title='units killed / lost'>Units K/L</th><th title='buildings destroyed / lost'>Bldg K/L</th><th>Food</th><th>Wood</th><th>Stone</th><th>Metal</th>" +
      "<th>Spent</th><th title='units trained'>Trained</th><th title='buildings built'>Built</th><th title='peak population'>Peak pop</th>" +
      "<th title='average elimination time'>Elim</th><th title='average score'>Score</th><th title='bot versions'>Bots</th></tr>";
    return head + rows.map((s) => {
      const places = (s.rounds || []).map((r) => r.placement).join(" ") || "—";
      const mine = mySlot && (s.slot || (s.nations || []).slice(-1)[0]) === mySlot;
      return `<tr class="${mine ? "me" : ""}"><td>${ranked ? s.rank : ""}</td><td><b>${esc(s.name)}</b><span class="members">${esc((s.members || []).join(", "))}</span></td>` +
        `<td><b>${num(s.infantry_killed)}</b></td><td><b>${num(s.civilians_killed)}</b></td><td><b>${num(s.civic_centres_destroyed)}</b></td>` +
        `<td><b>${num(s.rounds_won)}</b></td><td>${s.points}</td><td>${s.matches}</td><td>${places}</td>` +
        `<td>${num(s.units_killed)}/${num(s.units_lost)}</td><td>${num(s.buildings_destroyed)}/${num(s.buildings_lost)}</td>` +
        `<td>${num(s.food_gathered)}</td><td>${num(s.wood_gathered)}</td><td>${num(s.stone_gathered)}</td><td>${num(s.metal_gathered)}</td>` +
        `<td>${num(s.resources_spent)}</td><td>${num(s.units_trained)}</td><td>${num(s.buildings_built)}</td><td>${num(s.peak_population)}</td>` +
        `<td>${s.average_eliminated_t == null ? "—" : clock(s.average_eliminated_t)}</td><td>${s.average_score == null ? "—" : Number(s.average_score).toFixed(2)}</td>` +
        `<td>${(s.versions || []).map((v) => (v ? "v" + v : "starter bot")).join(" ")}</td></tr>`;
    }).join("");
  }

  function paintStandings(d) {
      const rows = d.standings || [];
      if (d.ranking_rule) document.getElementById("tn-rule").textContent = (rows.length && !anyMatchPlayed(rows) ? "Standings start after round 1. " : "") + d.ranking_rule;
      document.getElementById("tn-table").innerHTML = rows.length ? standingsRows(rows) : "<tr><td class='k'>no team has played a tournament match yet</td></tr>";
      if (rows.length) wireColumns(document.getElementById("tn-wrap"));
      const scrim = d.scrimmage || [];
      document.getElementById("tn-scrim").textContent = scrim.length ? `Practice lane (separate): ${scrim.map((s) => s.name + " " + s.wins + "W").join(", ")}` : "";
  }

  async function refreshStandings() {
    if (isPublic) return;  // the public poll carries the standings
    try {
      const r = await fetch("/api/tournament/standings", { headers: headers(), cache: "no-store" });
      if (r.ok) paintStandings(await r.json());
    } catch (_) { /* next poll */ }
  }

  if (prefix === "t" && !isPublic) {
    fetch("/api/whoami", { headers: headers() }).then((r) => r.json()).then((w) => { mySlot = w.slug || ""; }).catch(() => {});
  }

  if (isAdmin) {
    box.querySelectorAll("[data-tn]").forEach((button) => {
      button.addEventListener("click", async () => {
        const question = button.getAttribute("data-confirm");
        if (question && !confirm(question)) return;
        const action = button.getAttribute("data-tn");
        let d;
        try {
          const r = await fetch("/api/admin/tournament/" + action, { method: "POST", headers: { "Authorization": "Bearer " + key() } });
          d = await r.json().catch(() => ({}));
          if (!r.ok) d.ok = false;
        } catch (e) { d = { ok: false, error: "web server unreachable" }; }
        // /admin/<key>/tournament (standings.html) has no toast or error bar: say it in the card too.
        const line = document.getElementById("tn-msg");
        if (line) {
          line.className = "tn-msg " + (d.ok ? "ok" : "bad");
          line.style.color = d.ok ? "var(--good, #3FB950)" : "var(--bad, #E24B4B)";
          line.textContent = d.ok ? (d.text || "done: " + action) : "Failed: " + (d.error || action);
          clearTimeout(line._t);
          line._t = setTimeout(() => { line.textContent = ""; }, 8000);
        }
        const bar = document.getElementById("errbar");
        if (bar) { bar.hidden = !!d.ok; bar.textContent = d.ok ? "" : "Tournament " + action + " failed: " + (d.error || "error"); }
        const toast = document.getElementById("toast");
        if (toast) { toast.textContent = d.ok ? (d.text || "tournament " + action) : "FAILED: tournament " + action; toast.style.display = "block"; setTimeout(() => { toast.style.display = "none"; }, 2400); }
        refreshStatus();
      });
    });
  }

  refreshStatus();
  refreshStandings();
  setInterval(refreshStatus, 5000);
  setInterval(refreshStandings, 15000);
  setInterval(paintStatus, 500);
})();
