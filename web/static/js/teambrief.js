(function () {
  const key = location.pathname.split("/").filter(Boolean)[1] || "";
  const host = document.getElementById("brief");
  if (!host) return;
  // Ask for a briefing only once a round has been revealed: before that the answer is a 404 (a console error).
  fetch("/api/public/tournament", { cache: "no-store" })
    .then((r) => (r.ok ? r.json() : Promise.reject()))
    .then((t) => ((t.revealed_through || 0) > 0 ? fetch("/api/history/briefing?team=" + encodeURIComponent(key)) : Promise.reject()))
    .then((r) => (r.ok ? r.json() : Promise.reject()))
    .then((b) => { host.innerHTML = renderBriefing(b) + `<p><a href="/history/${key}">All past matches</a></p>`; })
    .catch(() => { host.innerHTML = '<h2>Round briefing</h2><p class="k note">Appears after the first round ends. <a href="/history/' + key + '">Past games</a></p>'; });
})();
