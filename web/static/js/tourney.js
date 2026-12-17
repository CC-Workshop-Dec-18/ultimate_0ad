/* Tournament of rounds on the team, spectator and admin pages: stage, round x/total, the countdown to
 * the next match, a link to the revealed round, the standings table, and (admin) the controls.
 * Reads GET /api/rounds and GET /api/tournament/standings with the page's key. */
(function () {
  const box = document.getElementById("tourney");
  if (!box) return;
  const key = () => window.ARENA_KEY || "";
  const isPublic = !key();  // /standings and /spectate: no key, /api/public/tournament only
  const prefix = location.pathname.split("/").filter(Boolean)[0] || "t";
  const isAdmin = prefix === "admin";
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const num = (v) => (v == null ? "—" : Number(v).toLocaleString());
  const clock = (s) => { s = Math.max(0, Math.round(s)); return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0"); };
  const SCORING_RULE = "Ranking: infantry killed, then civilians killed, then civic centres destroyed, then rounds won, summed over the rounds. " +
    "Points break ties: each match gives points by placement, 8 for first of 8 down to 1 for last. " +
    "A match ends when one side has conquered the rest, or at the time cap, where teams still standing rank first, then by score and population, then kills.";
  const STAGE = { idle: "Not started", match: "Match", review: "Review", finished: "Finished" };
  let status = null, statusAt = 0, mySlot = "";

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
      </div></div>` : ""}
    <div class="standings-wrap"><table class="standings-table" id="tn-table"></table></div>
    <p class="k scoring-rule">${SCORING_RULE}</p>
    <div class="k" id="tn-scrim"></div>`;

  function headers() { return isPublic ? {} : { "X-Team-Key": key() }; }

  function paintStatus() {
    if (!status) return;
    const t = status.tournament || {};
    const stage = t.stage || "idle";
    const el = document.getElementById("tn-stage");
    el.className = "stage " + stage;
    el.textContent = STAGE[stage] || stage;
    // A finished tournament stays on screen until the organiser starts the next one: say it is the last one.
    const last = stage === "finished" ? "last tournament · " : "";
    document.getElementById("tn-round").textContent = t.rounds_total ? `${last}round ${t.round || 0} of ${t.rounds_total}` : "";
    const left = t.review_left_s == null ? null : t.review_left_s - (Date.now() - statusAt) / 1000;
    const count = document.getElementById("tn-count");
    const note = document.getElementById("tn-note");
    if (t.is_paused) { count.textContent = ""; note.innerHTML = "<span class='paused'>paused</span>"; }
    else if (stage === "review" && left != null) {
      count.textContent = clock(left);
      note.textContent = t.next_match_round ? `until match ${t.next_match_round}. Uploads now play in that match.` : "until the next match";
    } else if (stage === "match") { count.textContent = ""; note.textContent = "fog on. Everything is revealed when it ends."; }
    else { count.textContent = ""; note.textContent = stage === "finished" ? "final standings of the last tournament below; the next one starts when the organiser starts it" : ""; }
    if (document.body.classList.contains("spectator")) document.body.classList.toggle("in-review", stage === "review");
    // One tournament at a time: no Start button (a mis-tap on a phone) while one runs.
    const start = box.querySelector('[data-tn="start"]');
    if (start) start.hidden = stage === "match" || stage === "review";
  }

  function paintLinks() {
    const rows = (status && status.rounds) || [];
    const base = isAdmin ? "/admin/" + key() + "/rounds/" : "/rounds/";  // round pages are public; /team/<slug>/rounds does not exist
    const links = rows.filter((r) => r.is_revealed).map((r) =>
      `<a href="${base}${r.round}">Round ${r.round}${r.winner ? " · " + esc(r.winner) + " won" : ""}${r.ended_by === "cap" ? " (time cap)" : ""}</a>`);
    document.getElementById("tn-links").innerHTML = links.length ? "Revealed: " + links.reverse().join(" ") : "";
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

  function standingsRows(rows) {
    const head = "<tr><th>#</th><th>Team</th><th title='enemy infantry killed'>Infantry kills</th><th title='enemy civilians killed'>Civilian kills</th>" +
      "<th title='enemy civic centres destroyed'>CCs destroyed</th><th title='rounds won'>Rounds won</th>" +
      "<th title='placement points (tiebreak)'>Pts</th><th title='matches'>M</th><th title='placements by round'>Places</th>" +
      "<th title='units killed / lost'>Units K/L</th><th title='buildings destroyed / lost'>Bldg K/L</th><th>Food</th><th>Wood</th><th>Stone</th><th>Metal</th>" +
      "<th>Spent</th><th title='units trained'>Trained</th><th title='buildings built'>Built</th><th title='peak population'>Peak pop</th>" +
      "<th title='average elimination time'>Elim</th><th title='average score'>Score</th><th title='bot versions'>Bots</th></tr>";
    return head + rows.map((s) => {
      const places = (s.rounds || []).map((r) => r.placement).join(" ") || "—";
      const mine = mySlot && (s.slot || (s.nations || []).slice(-1)[0]) === mySlot;
      return `<tr class="${mine ? "me" : ""}"><td>${s.rank}</td><td><b>${esc(s.name)}</b><span class="members">${esc((s.members || []).join(", "))}</span></td>` +
        `<td><b>${num(s.infantry_killed)}</b></td><td><b>${num(s.civilians_killed)}</b></td><td><b>${num(s.civic_centres_destroyed)}</b></td>` +
        `<td><b>${num(s.rounds_won)}</b></td><td>${s.points}</td><td>${s.matches}</td><td>${places}</td>` +
        `<td>${num(s.units_killed)}/${num(s.units_lost)}</td><td>${num(s.buildings_destroyed)}/${num(s.buildings_lost)}</td>` +
        `<td>${num(s.food_gathered)}</td><td>${num(s.wood_gathered)}</td><td>${num(s.stone_gathered)}</td><td>${num(s.metal_gathered)}</td>` +
        `<td>${num(s.resources_spent)}</td><td>${num(s.units_trained)}</td><td>${num(s.buildings_built)}</td><td>${num(s.peak_population)}</td>` +
        `<td>${s.average_eliminated_t == null ? "—" : clock(s.average_eliminated_t)}</td><td>${s.average_score == null ? "—" : Number(s.average_score).toFixed(2)}</td>` +
        `<td>${(s.versions || []).map((v) => (v ? "v" + v : "starter")).join(" ")}</td></tr>`;
    }).join("");
  }

  function paintStandings(d) {
      const rows = d.standings || [];
      document.getElementById("tn-table").innerHTML = rows.length ? standingsRows(rows) : "<tr><td class='k'>no team has played a tournament match yet</td></tr>";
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
