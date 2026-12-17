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
    return `<tr><td>${esc(t.team)}</td><td><span class="tag">${esc(t.status)}</span></td><td>${esc(t.by || "")}</td>` +
      `<td><code>${esc((t.sha || "").slice(0, 8))}</code></td><td>${seconds}</td><td>${usd}</td><td class="k">${esc(t.reason || "")}</td></tr>`;
  }

  async function refresh() {
    const r = await fetch("/api/admin/generations", { headers: { "Authorization": "Bearer " + (g.ARENA_KEY || "") }, cache: "no-store" });
    if (!r.ok) return;
    const d = await r.json();
    const html = (d.teams || []).map(row).join("") || `<tr><td colspan="7" class="k">no teams</td></tr>`;
    if (html !== painted) { el("eng-rows").innerHTML = html; painted = html; }  // repaint only on change (no flicker)
    el("eng-round").textContent = `round ${d.round}`;
    el("eng-cost").textContent = `· $${Number(d.total_usd || 0).toFixed(2)} so far over ${d.generations || 0} prompt(s)`;
  }

  refresh();
  setInterval(refresh, 5000);
})();
