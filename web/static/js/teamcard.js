/* Team page: our nation-team (the people on it, Slack channel, Linear project, record) and our latest practice-lane games. */
(function () {
  const g = window;
  const el = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  // The team is the slug in /team/<slug> (read here too, so an old cached common.js cannot leave "Loading…").
  const pathSlug = (location.pathname.match(/^\/team\/([a-z]+)/) || [])[1] || "";
  const key = () => g.ARENA_KEY || pathSlug;
  const KIND = { live: "Main game", scrimmage: "Practice" };
  const fmtT = (s) => (s == null ? "—" : Math.floor(s / 60) + ":" + String(Math.floor(s % 60)).padStart(2, "0"));
  if (!el("team-card")) return;

  function recordsTable(records) {
    if (!records.length) return "";
    return "<tr><th></th><th>Games</th><th>W</th><th>L</th><th>Avg score</th></tr>" + records.map((r) =>
      `<tr><td>${KIND[r.kind] || esc(r.kind)}</td><td>${r.games}</td><td>${r.wins}</td><td>${r.losses}</td><td>${Number(r.average_score).toFixed(2)}</td></tr>`).join("");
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
    const table = el("team-records");
    table.innerHTML = recordsTable(d.records || []);
    table.hidden = !(d.records || []).length;
  }

  function gameItem(s) {
    const result = s.result === "win" ? "<span class='win'>WIN</span>" : `${esc(s.result)} · place ${s.placement}/${s.teams_in_match || "?"}`;
    const when = s.ended_at ? new Date(s.ended_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "";
    const problems = s.reject_count + s.error_count;
    const errors = (s.errors || []).map((e) => `<div class="err">${fmtT(e.t)} ${esc(e.text)}</div>`).join("");
    return `<li><b>${result}</b> · score ${Number(s.score).toFixed(2)} · bot v${s.version_no || "starter"}${s.bot_hash ? ` <code>${esc(String(s.bot_hash).slice(0, 12))}</code>` : ""}` +
      ` <span class="secondary">${esc(s.slot)} · ${when}${s.ended_by === "cap" ? " · time limit" : ""}</span>` +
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
  refreshScrimmages();
  setInterval(refreshTeam, 30000);
  setInterval(refreshScrimmages, 20000);
})();
