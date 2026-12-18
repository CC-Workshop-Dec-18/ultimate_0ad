/* Admin page: each team's engineer (waiting / queued / writing / checking / ready / failed), the round its
 * prompt is for, and the running token cost (GET /api/admin/generations, written by tools/team_watcher.py). */
(function () {
  const g = window;
  const el = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  if (!el("eng-rows")) return;
  let painted = "";

  function row(t) {
    const seconds = t.seconds == null ? "" : esc(Math.round(t.seconds)) + " s";
    const usd = t.usd == null ? "" : "$" + esc(Number(t.usd).toFixed(2));
    const nation = String(t.team || "").replace(/^./, (c) => c.toUpperCase());
    const status = String(t.status || "").replace(/^./, (c) => c.toUpperCase());
    return `<tr><td>${esc(nation)}</td><td><span class="eng-status ${esc(t.status)}">${esc(status)}</span></td><td>${esc(t.by || "")}</td>` +
      `<td><code>${esc((t.sha || "").slice(0, 8))}</code></td><td>${seconds}</td><td>${usd}</td><td class="k">${esc(t.reason || "")}</td></tr>`;
  }

  async function refresh() {
    let d;
    try {
      const r = await fetch("/api/admin/generations", { headers: { "Authorization": "Bearer " + (g.ARENA_KEY || "") }, cache: "no-store" });
      if (!r.ok) return;
      d = await r.json();
    } catch (_) { return; }  // next poll
    document.dispatchEvent(new CustomEvent("arena:generations", { detail: d }));  // the tournament maker's "bots ready" chips
    // Only the teams of the tournament the maker set up (adminmaker.js shares them); every team before any plan.
    const playing = g.ArenaPlanTeams && g.ArenaPlanTeams.length ? new Set(g.ArenaPlanTeams) : null;
    const html = (d.teams || []).filter((t) => !playing || playing.has(t.team)).map(row).join("") || `<tr><td colspan="7" class="k">no teams</td></tr>`;
    if (html !== painted) { el("eng-rows").innerHTML = html; painted = html; }  // repaint only on change (no flicker)
    el("eng-round").textContent = `round ${d.round}`;
    const prompts = d.generations || 0;
    el("eng-cost").textContent = `· $${Number(d.total_usd || 0).toFixed(2)} spent on ${prompts} prompt${prompts === 1 ? "" : "s"}`;
  }

  refresh();
  setInterval(refresh, 5000);
})();
