/* Team page: our nation-team (the people on it, Slack channel, Linear project, record) and our latest practice-lane games. */
(function () {
  const g = window;
  const el = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  // The team is the slug in /team/<slug> (read here too, so an old cached common.js cannot leave "Loading…").
  const pathSlug = (location.pathname.match(/^\/team\/([a-z]+)/) || [])[1] || "";
  const key = () => g.ARENA_KEY || pathSlug;
  // Game info card: the stats and state links narrowed to this team (?civ= takes a team slug).
  if (pathSlug) {
    document.querySelectorAll("[data-civ-link]").forEach((a) => { a.href = "/api/game/stats?civ=" + pathSlug; });
    document.querySelectorAll("[data-team-link]").forEach((a) => { a.href = "/api/state?team=" + pathSlug; });
  }
  const fmtT = (s) => (s == null ? "—" : Math.floor(s / 60) + ":" + String(Math.floor(s % 60)).padStart(2, "0"));
  if (!el("team-card")) return;

  // Pure: this tournament's record for the team, per round, in words ("2 rounds played · 0 won · 9 pts · 4th of 8").
  function recordLine(row, of) {
    if (!row || !row.matches) return "";
    const nth = (n) => n + (n % 10 === 1 && n % 100 !== 11 ? "st" : n % 10 === 2 && n % 100 !== 12 ? "nd" : n % 10 === 3 && n % 100 !== 13 ? "rd" : "th");
    return `${row.matches} ${row.matches === 1 ? "round" : "rounds"} played · ${row.wins} won · ${row.points} pts` + (row.rank ? ` · ${nth(row.rank)} of ${of}` : "");
  }

  async function refreshRecord() {
    try {
      const r = await fetch("/api/tournament/standings", { cache: "no-store" });
      if (!r.ok) return;
      const d = await r.json();
      const rows = d.standings || [];
      const line = recordLine(rows.find((row) => row.slot === key()), rows.length);
      const box = el("team-records");
      box.textContent = line ? "This tournament: " + line : "";
      box.hidden = !line;
    } catch (_) { /* next poll */ }
  }

  async function refreshTeam() {
    if (!key()) return;
    let d;
    try {
      const r = await fetch("/api/team", { headers: { "X-Team-Key": key() }, cache: "no-store" });
      if (!r.ok) return;
      d = await r.json();
    } catch (_) { return; }
    el("team-nation").textContent = "· " + (d.nation || d.slot);
    const people = d.people || [];
    el("team-who").innerHTML =
      `<div class="members-line">${people.length ? people.map(esc).join(", ") : `nobody yet: <a href="/join">join ${esc(d.nation)}</a>`}</div>` +
      `<div class="k team-links">Slack <a href="${esc(d.slack_url)}" target="_blank" rel="noopener">${esc(d.slack_channel)}</a>` +
      ` · Linear <a href="${esc(d.linear_url)}" target="_blank" rel="noopener">${esc(d.linear_project)}</a></div>`;
  }

  function gameItem(s) {
    const result = s.result === "win" ? "<span class='win'>WIN</span>" : `${esc(s.result)} · place ${s.placement}/${s.teams_in_match || "?"}`;
    const when = s.ended_at ? new Date(s.ended_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "";
    const problems = s.reject_count + s.error_count;
    const errors = (s.errors || []).map((e) => `<div class="err">${fmtT(e.t)} ${esc(e.text)}</div>`).join("");
    return `<li><b>${result}</b> · score ${Number(s.score).toFixed(2)} · bot v${s.version_no || "starter"}` +
      ` <span class="secondary">${esc(s.slot)} · ${when}${s.ended_by === "cap" ? " · time limit" : s.ended_by === "admin" ? " · ended by organiser" : ""}</span>` +
      (problems ? `<details><summary>${s.reject_count} rejected orders, ${s.error_count} bot errors</summary>${errors}</details>` : "<div class='k'>no rejects</div>") +
      "</li>";
  }

  async function refreshScrimmages() {
    if (!key()) return;
    let d;
    try {
      const r = await fetch("/api/scrimmages?limit=8", { headers: { "X-Team-Key": key() }, cache: "no-store" });
      if (!r.ok) return;
      d = await r.json();
    } catch (_) { return; }
    const rec = d.record;
    el("scrim-summary").textContent = rec ? `${rec.games} games · ${rec.wins} wins · avg score ${Number(rec.average_score).toFixed(2)}` : "";
    el("scrim-list").innerHTML = (d.scrimmages || []).map(gameItem).join("") || "<li class='k'>no practice games yet: they start within minutes of your team's first bot</li>";
  }

  refreshTeam();
  refreshRecord();
  refreshScrimmages();
  setInterval(refreshRecord, 20000);
  setInterval(refreshTeam, 30000);
  setInterval(refreshScrimmages, 20000);
})();
