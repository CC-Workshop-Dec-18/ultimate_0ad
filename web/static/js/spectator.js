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

  let tickerKey = "";
  function ticker(s) {
    const kills = s.kills || [];
    const key = kills.map((k) => (k.t || "") + ":" + (k.text || "")).join("|") || "empty";
    if (key === tickerKey) return;
    tickerKey = key;
    const bits = (kills.length ? kills : [{ text: "waiting for first blood" }]).map((k) =>
      `<span>${esc(k.text)}</span>`
    );
    $("ticker-track").innerHTML = bits.concat(bits).join(" · ");
  }

  let feedKey = "";
  function feed(s) {
    const teams = {};
    (s.teams || []).forEach((t) => { teams[t.player] = t; });
    const items = (s.feed || []).slice(0, 40);
    const key = items.map((e) => e.t + ":" + e.text).join("|");
    if (key === feedKey) return;
    feedKey = key;
    $("feed").innerHTML = items.map((e) => {
      const t = teams[e.player];
      const reject = e.rejected || e.source === "bot" || e.source === "order"
        || /^(bot code rejected|bot rejected|orders? rejected|dropped orders|orders dropped)/i.test(e.text || "");
      const c = reject ? "var(--bad)" : (t ? t.color : "#777");
      const n = t ? t.name : "Arena";
      const kind = reject ? (e.source || "reject") : e.kind;
      return `<div class="ev${reject ? " reject" : ""}" style="--c:${c}"><small>${fmt(e.t)} · ${esc(n)} · ${esc(kind)}</small><br>${esc(e.text)}</div>`;
    }).join("");
  }

  startArena((d) => {
    snap = d;
    $("clock").textContent = fmt(d.t);
    $("match").textContent = "match " + (d.match || "A") + " · " + (d.status || "running");
    renderLegend($("legend"), d, { fog: false });
    standings(d);
    ticker(d);
    feed(d);
    ready();
  });
})();
