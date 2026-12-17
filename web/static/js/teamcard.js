/* Team page: our team of people (name, members, record) and our latest practice-lane games. */
(function () {
  const g = window;
  const el = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const key = () => g.ARENA_KEY || "";
  const KIND = { live: "Main game", scrimmage: "Practice" };
  const fmtT = (s) => (s == null ? "—" : Math.floor(s / 60) + ":" + String(Math.floor(s % 60)).padStart(2, "0"));
  if (!el("team-card")) return;
  let editing = false;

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
    el("team-nation").textContent = "· plays " + (d.nation || d.slot);
    const t = d.team;
    if (!t) {
      el("team-who").innerHTML = `<p>No team has joined as ${esc(d.nation)} yet. <a href="/join">Join the Arena</a> to make your team.</p>`;
      el("team-members-form").hidden = true;
    } else {
      el("team-who").innerHTML = `<div><b>${esc(t.name)}</b></div><div class="members-line">${(t.members || []).map(esc).join(", ") || "—"}</div>`;
      el("team-members-form").hidden = false;
      if (!editing) el("team-members").value = (t.members || []).join("\n");
    }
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
    el("scrim-list").innerHTML = (d.scrimmages || []).map(gameItem).join("") || "<li class='k'>no practice games yet: upload a bot and they start within minutes</li>";
  }

  el("team-members").addEventListener("focus", () => { editing = true; });
  el("team-members-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const status = el("team-members-status");
    status.textContent = "Saving…";
    try {
      const r = await fetch("/api/team", {
        method: "PATCH",
        headers: { "X-Team-Key": key(), "Content-Type": "application/json" },
        body: JSON.stringify({ members: el("team-members").value }),
      });
      const d = await r.json().catch(() => ({}));
      status.textContent = r.ok ? "Saved" : (d.error || "HTTP " + r.status);
      if (r.ok) { editing = false; refreshTeam(); }
    } catch (_) { status.textContent = "Could not reach the server"; }
  });

  refreshTeam();
  refreshScrimmages();
  setInterval(refreshTeam, 30000);
  setInterval(refreshScrimmages, 20000);
})();
