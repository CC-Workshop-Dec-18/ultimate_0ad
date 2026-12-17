(function () {
  const key = location.pathname.split("/").filter(Boolean)[1] || "";
  const host = document.getElementById("brief");
  if (!host) return;
  fetch("/api/history/briefing", { headers: { "Authorization": "Bearer " + key } })
    .then((r) => (r.ok ? r.json() : Promise.reject()))
    .then((b) => { host.innerHTML = renderBriefing(b) + `<p><a href="/history/${key}">All games and retros</a></p>`; })
    .catch(() => { host.innerHTML = '<h2>Round briefing</h2><p class="k note">Appears after the first round ends. <a href="/history/' + key + '">Past games</a></p>'; });
})();
