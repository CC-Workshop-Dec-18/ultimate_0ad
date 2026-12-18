/* /spectate, the public projector: stage and countdown, a scoreboard of public numbers (tournament points,
 * wins, the match clock), and after each match the revealed round (map, fights, timeline) beside it.
 * During a match it shows nothing a team could not already see: no positions, armies or rival numbers.
 * Reads GET /api/public/tournament (every 5 s) and GET /api/public/live (every 2 s); no key. */
(function () {
  /** Has any team finished a tournament match yet? Before that every row is zeros and dashes,
      so the board shows no rank numbers and says when the standings start. Pure. */
  function anyMatchPlayed(rows) {
    return (rows || []).some((row) => Number(row.matches) > 0 || Number(row.points) > 0 || Number(row.rounds_won) > 0);
  }
  const BEFORE_FIRST = "Standings start after round 1.";
  /** The revealed round inside the projector: the round page without its site chrome. */
  const embedUrl = (round) => "/rounds/" + Number(round) + "?embed=1";
  /** What the projector hides inside the embedded round page: site nav, bottom bar, footer, the page's
      own header pills and its list of rounds (the projector's header already says the round). */
  const EMBED_CSS = ".site-nav, .site-foot, .key-stop, body > header, .round-nav { display: none !important; } " +
    "body, body.hasnav { padding: 0 !important; margin: 0 !important; } main.round { padding-top: 8px !important; }";
  if (typeof module === "object" && module.exports) module.exports = { anyMatchPlayed, BEFORE_FIRST, embedUrl, EMBED_CSS };
  if (typeof document === "undefined") return;
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const clock = (s) => { s = Math.max(0, Math.round(Number(s) || 0)); return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0"); };
  const STAGE = { idle: "Waiting for round 1", match: "Match", review: "Review", finished: "Tournament finished" };
  let board = null, boardAt = 0, live = null, shownRound = 0, coloursRound = 0;
  // Team colours by slot and by lower-case name: the live feed lists teams only during a match, so the
  // revealed round's teams fill them in during a review (otherwise every swatch was grey).
  const colors = {};
  function remember(teams) {
    for (const team of teams || []) {
      if (!team || !team.color) continue;
      for (const key of [team.slug, team.slot, team.name, team.nation]) if (key) colors[String(key).toLowerCase()] = team.color;
    }
  }

  function stageText(t) {
    if (t.stage === "match") return `Round ${t.round} of ${t.rounds_total || t.rounds_planned || "?"}: match`;
    if (t.stage === "review") return `Round ${t.round}: review`;
    return STAGE[t.stage] || t.stage || "…";
  }

  function paintHeader() {
    if (!board) return;
    const t = board.tournament || {};
    $("sp-stage").textContent = stageText(t);
    const left = t.review_left_s == null ? null : t.review_left_s - (Date.now() - boardAt) / 1000;
    $("sp-count").textContent = t.is_paused ? "paused"
      : t.stage === "review" && left != null ? `next match in ${clock(left)}`
      : t.stage === "match" && live && live.is_live ? `game time ${clock(live.game_time_s)}` : "";
  }

  const count = (value) => (value == null ? "—" : Number(value).toLocaleString());

  function paintBoard() {
    if (!board) return;
    const rows = board.standings || [];
    const color = (row) => colors[row.slot] || colors[String(row.name || "").toLowerCase()] || "#888";
    const ranked = anyMatchPlayed(rows);
    $("sp-table").innerHTML = rows.length
      ? "<tr><th>#</th><th>Team</th>" + [["Infantry kills", "Inf"], ["Civilian kills", "Civ"], ["CCs destroyed", "CC"], ["Rounds won", "Won"], ["Points", "Pts"]]
        .map(([long, short]) => `<th class='num' title='${long}'><span class='long'>${long}</span><span class='short'>${short}</span></th>`).join("") + "</tr>" +
        rows.map((row) => `<tr><td>${ranked ? row.rank : ""}</td><td class="team"><span class="sw" style="background:${esc(color(row))}"></span>${esc(row.name)}</td>` +
          `<td class="num"><b>${count(row.infantry_killed)}</b></td><td class="num"><b>${count(row.civilians_killed)}</b></td>` +
          `<td class="num"><b>${count(row.civic_centres_destroyed)}</b></td><td class="num"><b>${count(row.rounds_won)}</b></td>` +
          `<td class="num">${row.points}</td></tr>`).join("")
      : "<tr><td class='k'>No match has finished yet.</td></tr>";
    const t = board.tournament || {};
    const rule = board.ranking_rule || "How ranking works: rounds won, then points, then infantry kills, civilian kills, civic centres destroyed.";
    $("sp-note").textContent = (rows.length && !ranked ? BEFORE_FIRST + " " : "") + rule + (t.stage === "match" ? " Fog is on while the match plays: the map, fights and every team's stats open here when it ends." : "");
  }

  function paintRound() {
    const through = (board && board.revealed_through) || 0;
    const stage = board && board.tournament ? board.tournament.stage : "idle";
    const show = through > 0 && stage !== "match";
    $("sp-round").hidden = !show;
    document.body.classList.toggle("sp-solo", !show);
    if (show && shownRound !== through) {
      $("sp-frame").src = embedUrl(through);
      shownRound = through;
    }
    $("sp-phone-round").innerHTML = through > 0 ? ` or <a href="/rounds/${through}">open round ${through}</a>` : "";
    if (!show) shownRound = 0;
  }

  async function getJson(path) {
    const r = await fetch(path, { cache: "no-store" });
    return r.ok ? r.json() : null;
  }

  async function refreshBoard() {
    try { const d = await getJson("/api/public/tournament"); if (d) { board = d; boardAt = Date.now(); paintBoard(); paintRound(); paintHeader(); } } catch (_) { /* next poll */ }
  }

  async function refreshLive() {
    try { const d = await getJson("/api/public/live"); if (d) { live = d; remember(d.teams); paintHeader(); } } catch (_) { /* next poll */ }
    const through = (board && board.revealed_through) || 0;
    if (through > 0 && coloursRound !== through) {
      coloursRound = through;
      try { const round = await getJson("/api/public/rounds/" + through); if (round) { remember(round.teams); paintBoard(); } } catch (_) { coloursRound = 0; }
    }
  }

  // Strip the site chrome from the embedded round page each time it loads (same origin).
  $("sp-frame").addEventListener("load", () => {
    try {
      const doc = $("sp-frame").contentDocument;
      if (!doc || doc.getElementById("sp-embed-css")) return;
      const style = doc.createElement("style");
      style.id = "sp-embed-css";
      style.textContent = EMBED_CSS;
      doc.head.appendChild(style);
    } catch (_) { /* another origin: leave it */ }
  });

  refreshBoard();
  refreshLive();
  setInterval(refreshBoard, 5000);
  setInterval(refreshLive, 2000);
  setInterval(paintHeader, 500);
})();
