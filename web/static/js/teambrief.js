(function () {
  const key = location.pathname.split("/").filter(Boolean)[1] || "";
  const host = document.getElementById("brief");
  if (!host) return;
  // Shown in the review too (that is when it helps); refreshed so a new round's briefing appears without a reload.
  let shown = "";
  function load() {
    fetch("/api/history/briefing", { headers: { "Authorization": "Bearer " + key }, cache: "no-store" })
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((b) => { const html = renderBriefing(b) + `<p><a href="/history/${key}">All past matches</a></p>`; if (html !== shown) host.innerHTML = shown = html; })
      .catch(() => { if (!shown) host.innerHTML = '<h2>Round briefing</h2><p class="k note">Appears after the first round ends. <a href="/history/' + key + '">Past games</a></p>'; });
  }
  load();
  setInterval(load, 30000);
})();
