(function () {
  const key = location.pathname.split("/").filter(Boolean)[1] || "";
  const host = document.getElementById("brief");
  if (!host) return;
  // Ask only once a round has been revealed (before that the answer is a 404, a console error), and keep it fresh
  // so a new round's briefing appears in the review without a reload.
  let shown = "";
  const empty = '<h2>Round briefing</h2><p class="k note">Appears after the first round ends. <a href="/history/' + key + '">Past games</a></p>';
  function load() {
    fetch("/api/public/tournament", { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((t) => ((t.revealed_through || 0) > 0 ? fetch("/api/history/briefing?team=" + encodeURIComponent(key), { cache: "no-store" }) : Promise.reject()))
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((b) => { const html = renderBriefing(b) + `<p><a href="/history/${key}">All past matches</a></p>`; if (html !== shown) host.innerHTML = shown = html; })
      .catch(() => { if (!shown) host.innerHTML = shown = empty; });
  }
  load();
  setInterval(load, 30000);
})();
