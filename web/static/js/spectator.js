(function () {
  let snap = null;
  loopMinimap("map", () => snap, { fog: false, frame: "map" });
  if (window.ArenaFullView) ArenaFullView.attach({ canvasId: "map", getSnap: () => snap, mode: "live" });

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

  // The runner shows the team-of-people name; the nation it plays is secondary detail.
  function nationLabel(r, t) {
    const nation = String(t.slug || t.team || "");
    if (!nation || String(r.name || "").toLowerCase() === nation.toLowerCase()) return "";
    return ` <span class="secondary">${esc(nation.charAt(0).toUpperCase() + nation.slice(1))}</span>`;
  }

  function standings(s) {
    const byP = {};
    (s.teams || []).forEach((t) => { byP[t.player] = t; });
    const labels = resourceLabels(s);
    const rows = s.standings || [];
    // No live rows (before a match, or in a review once the match is over): the round table above already shows
    // the results, so the box steps aside instead of saying "appears when the next match starts".
    const card = $("standings").closest(".card");
    if (card) card.hidden = !rows.length;
    if (!rows.length) { $("standings").innerHTML = ""; return; }
    $("standings").innerHTML = rows.map((r) => {
      const t = byP[r.player] || {};
      const st = r.state && r.state !== "active" ? r.state : "";
      return `<article class="st">
        <div class="st-top">
          <span class="rank">${r.rank}</span>
          <span class="sw" style="background:${r.color}"></span>
          <b>${esc(r.name)}</b>${nationLabel(r, t)}
          <small>${esc(r.phase || "")}${st ? " · " + st : ""}</small>
          <span class="pct" title="share of the map inside this team's territory">holds ${Math.round(r.percentMapControlled)}% of the map</span>
        </div>
        <div class="st-res">${resBits(t, labels)}</div>
        <div class="st-force">${forceBits(t.force)}</div>
        <div class="st-stats">${r.enemyUnitsKilled} killed · ${r.unitsLost} lost · pop ${r.pop}</div>
      </article>`;
    }).join("");
  }

  // The public kill feed is fights only: a team's rejected orders (unnamed here) stay in History.
  function killfeed(s) {
    const notReject = (e) => !(window.isRejectFeed && isRejectFeed(e)) && String((e && e.kind) || "") !== "reject";
    paintKillfeed($("killfeed"), Object.assign({}, s, {
      feed: (s.feed || []).filter(notReject), events: (s.events || []).filter(notReject), kills: s.kills,
    }));
  }

  function feed(s) {
    if (!(s.feed || []).length) return; // keep the "appears when the next match starts" line
    paintHistory($("feed"), s);
  }

  function matchEnded(d) {
    return window.matchEnded(d);
  }

  function matchBits(d) {
    const map = (d.map && d.map.name) || "";
    const raw = String(d.run_id || d.match_id || "");
    const placeholder = !raw || /^(a|match|default|none)$/i.test(raw);
    const minted = /^[0-9a-f]{8,14}$/i.test(raw);
    const run = placeholder || minted ? "" : raw;
    const bits = [map, run];
    const winner = (d.standings || []).find((r) => r.state === "won")
      || (d.teams || []).find((t) => t.state === "won");
    if (winner) bits.push((winner.name || winner.team || "winner") + " won");
    return bits.filter(Boolean).join(" · ");
  }

  startArena((d) => {
    snap = d;
    $("clock").textContent = fmt(gameTime(d));
    if (window.ArenaFullView) ArenaFullView.paintLiveHeader(document, d);
    $("match").textContent = matchBits(d);
    if (matchEnded(d)) setLive("ended");
    renderLegend($("legend"), d, { fog: false });
    standings(d);
    killfeed(d);
    feed(d);
    ready();
  });
})();
