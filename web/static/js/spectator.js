(function () {
  let snap = null;
  loopMinimap("map", () => snap, { fog: false, frame: "map" });

  function forceBits(force) {
    const lines = forceLines(force);
    if (!lines.length) return "<span class='k'>no army</span>";
    return lines.map((r) => `<span class="bit"><i class="lg ${r.key === "civilians" ? "civilian" : r.key}"></i>${r.n} ${r.label}</span>`).join("");
  }

  function resBits(t, labels) {
    return (labels || resourceLabels(snap)).map((r) =>
      `<span class="rbit ${r.id}"><span class="k">${r.label}</span> ${Math.round((t.res || {})[r.id] || 0)}</span>`
    ).join("");
  }

  function standings(s) {
    const byP = {};
    (s.teams || []).forEach((t) => { byP[t.player] = t; });
    const labels = resourceLabels(s);
    $("standings").innerHTML = (s.standings || []).map((r) => {
      const t = byP[r.player] || {};
      const st = r.state && r.state !== "active" ? r.state : "";
      return `<article class="st">
        <div class="st-top">
          <span class="rank">${r.rank}</span>
          <span class="sw" style="background:${r.color}"></span>
          <b>${esc(r.name)}</b>
          <small>${esc(r.phase || "")}${st ? " · " + st : ""}</small>
          <span class="pct">${Math.round(r.percentMapControlled)}% map</span>
        </div>
        <div class="st-res">${resBits(t, labels)}</div>
        <div class="st-force">${forceBits(t.force)}</div>
        <div class="st-stats">${r.enemyUnitsKilled} killed · ${r.unitsLost} lost · pop ${r.pop}</div>
      </article>`;
    }).join("");
  }

  function isReject(e) {
    return isRejectFeed(e);
  }
  function killfeed(s) {
    paintKillfeed($("killfeed"), s);
  }

  let feedKey = "";
  function feed(s) {
    const teams = {};
    (s.teams || []).forEach((t) => { teams[t.player] = t; });
    const items = (s.feed || []).slice(0, 40).slice().reverse();
    const key = items.map((e) => e.t + ":" + e.text).join("|");
    if (key === feedKey) return;
    feedKey = key;
    const el = $("feed");
    if (!el) return;
    el.innerHTML = items.map((e) => {
      const t = teams[e.player];
      const reject = isReject(e);
      const c = reject ? "var(--bad)" : (t ? t.color : "#777");
      const n = t ? t.name : "Arena";
      const kind = reject ? (e.source || "reject") : e.kind;
      return `<div class="ev${reject ? " reject" : ""}" style="--c:${c}"><small>${fmt(e.t)} · ${esc(n)} · ${esc(kind)}</small><br>${esc(pluralSoldiers(e.text))}</div>`;
    }).join("");
    el.scrollTop = el.scrollHeight;
  }

  function matchEnded(d) {
    return window.matchEnded(d);
  }

  function matchBits(d) {
    const map = (d.map && d.map.name) || "";
    const bits = ["match " + (d.match || "A"), map];
    const winner = (d.standings || []).find((r) => r.state === "won")
      || (d.teams || []).find((t) => t.state === "won");
    if (winner) bits.push((winner.name || winner.team || "winner") + " won");
    else if (!matchEnded(d)) bits.push(d.status || "running");
    return bits.filter(Boolean).join(" · ");
  }

  startArena((d) => {
    snap = d;
    $("clock").textContent = fmt(gameTime(d));
    $("match").textContent = matchBits(d);
    if (matchEnded(d)) setLive("ended");
    renderLegend($("legend"), d, { fog: false });
    standings(d);
    killfeed(d);
    feed(d);
    ready();
  });
})();
