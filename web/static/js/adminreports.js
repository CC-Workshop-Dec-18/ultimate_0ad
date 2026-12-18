/* Admin: the bug reports from /report, newest first, with their Linear link or queue status, and
   'Retry now' for the queue (GET /api/admin/reports, POST /api/admin/reports/retry). */
(function () {
  const el = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const auth = () => ({ "Authorization": "Bearer " + window.ARENA_KEY });
  const REFRESH_MS = 20000;

  function linearCell(report) {
    if (report.status === "sent" && report.linear_url) {
      return `<a href="${esc(report.linear_url)}" target="_blank" rel="noopener">${esc(report.linear_identifier || "issue")}</a>`;
    }
    const why = report.last_error ? `<br><span class="k">${esc(report.last_error)}</span>` : "";
    return `<span class="pill">queued</span> <span class="k">${report.attempts} tries</span>${why}`;
  }

  function row(report) {
    const text = report.what_happened.length > 240 ? report.what_happened.slice(0, 240) + "…" : report.what_happened;
    const shot = report.has_screenshot
      ? ` · <a href="/api/report/${report.id}/screenshot?key=${encodeURIComponent(window.ARENA_KEY)}" target="_blank" rel="noopener">screenshot</a>` : "";
    const where = report.match_id ? `<br><span class="k">match ${esc(report.match_id)}${report.round ? " · round " + report.round : ""}</span>` : "";
    return `<tr><td>${report.id}</td><td class="secondary">${esc(report.created_at.replace("T", " ").replace("Z", ""))}</td>` +
      `<td style="white-space:pre-wrap;max-width:420px">${esc(text)}${report.expected ? `<br><span class="k">expected: ${esc(report.expected.slice(0, 160))}</span>` : ""}</td>` +
      `<td>${esc(report.page || "—")}<br><span class="k">${esc(report.device)}</span>${shot}${where}</td>` +
      `<td>${esc(report.reporter_name || "anonymous")}<br><span class="k">${esc(report.team || "")}</span></td><td>${linearCell(report)}</td></tr>`;
  }

  function paint(data) {
    const reports = data.reports || [];
    const queue = data.queue || {};
    el("br-summary").textContent = `${reports.length} · ${queue.queued || 0} queued`;
    el("br-queue").textContent = !queue.linear_enabled ? "Linear key not set: reports are stored and queued."
      : queue.workspace_error ? queue.workspace_error : (queue.last_run_at ? `last send ${queue.last_run_at}` : "");
    el("br-rows").innerHTML = reports.map(row).join("") || `<tr><td colspan="6" class="k">no reports yet</td></tr>`;
  }

  async function refresh() {
    if (!window.ARENA_KEY) return;
    try {
      const response = await fetch("/api/admin/reports", { headers: auth() });
      if (response.ok) paint(await response.json());
    } catch (_) { /* next refresh */ }
  }

  async function retry() {
    const button = el("br-retry");
    button.disabled = true;
    try {
      const response = await fetch("/api/admin/reports/retry", { method: "POST", headers: auth() });
      const answer = await response.json().catch(() => ({}));
      el("br-queue").textContent = response.ok ? `tried ${answer.tried}, sent ${answer.sent}${(answer.errors || []).length ? ": " + answer.errors.join("; ") : ""}` : (answer.error || "retry failed");
    } catch (_) {
      el("br-queue").textContent = "web server unreachable";
    } finally {
      button.disabled = false;
      setTimeout(refresh, 300);
    }
  }

  function start() {
    if (!el("bug-reports")) return;
    el("br-retry").addEventListener("click", retry);
    refresh();
    setInterval(refresh, REFRESH_MS);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})();
