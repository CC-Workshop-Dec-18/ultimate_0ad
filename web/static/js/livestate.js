/* /live's header line (FLOW-2 polish): the stage, round N of M and a countdown, the same words as the
   tournament sidebar (tsidebar.js stateWords). Reads GET /api/public/tournament every 5 s and ticks each second. */
(function () {
  const box = document.getElementById("live-state");
  if (!box || !window.ArenaSidebar) return;
  const { stateWords } = window.ArenaSidebar;
  let status = null, statusAt = 0;
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  function paint() {
    if (!status || !status.id) { box.innerHTML = `<span class="sb-badge">No tournament yet</span>`; return; }
    const words = stateWords(status, {}, status.id, (Date.now() - statusAt) / 1000);
    const link = `<a href="/tournaments/${encodeURIComponent(status.id)}">${esc(words.line)}</a>`;
    // The page's own pill already says Finished; the badge names a stage only while there is one.
    const badge = words.stage === "Finished" ? "" : `<span class="sb-badge ${esc(words.stage.split(" ")[0].toLowerCase())}">${esc(words.stage)}</span> `;
    box.innerHTML = `${badge}${link}` +
      (words.countdown ? ` <b class="live-count">${esc(words.countdown)}</b>` : "");
  }

  async function refresh() {
    try {
      if (window.ArenaLive) {
        const { data, changed } = await window.ArenaLive.getJson("/api/public/tournament");
        if (changed || !status) { status = data.tournament || null; statusAt = Date.now(); }
      } else {
        const response = await fetch("/api/public/tournament", { cache: "no-store" });
        if (response.ok) { status = (await response.json()).tournament || null; statusAt = Date.now(); }
      }
    } catch (_) { /* keep the last words */ }
    paint();
  }
  refresh();
  if (window.ArenaLive) window.ArenaLive.every(5000, refresh); else setInterval(() => { if (!document.hidden) refresh(); }, 5000);
  setInterval(paint, 1000);
})();
