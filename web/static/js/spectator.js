(function () {
  let snap = null;
  loopMinimap("map", () => snap, { fog: false });

  function standings(s) {
    const rows = s.standings || [];
    $("standings").innerHTML = rows.map((r) =>
      `<div class="st">
        <span class="rank">${r.rank}</span>
        <span><span class="sw" style="background:${r.color}"></span> <b>${r.name}</b>
          <small style="color:var(--dim)"> ${r.phase || ""} ${r.state && r.state !== "active" ? r.state : ""}</small></span>
        <span>${r.enemyUnitsKilled} k / ${r.unitsLost} l</span>
        <span class="pct">${Math.round(r.percentMapControlled)}%</span>
      </div>`
    ).join("");
  }

  function ticker(s) {
    const kills = s.kills || [];
    const bits = (kills.length ? kills : [{ text: "waiting for first blood" }]).map((k) =>
      `<span>${k.text}</span>`
    );
    // Duplicate for a seamless marquee.
    $("ticker-track").innerHTML = bits.concat(bits).join(" · ");
  }

  function feed(s) {
    const teams = {};
    (s.teams || []).forEach((t) => { teams[t.player] = t; });
    $("feed").innerHTML = (s.feed || []).slice(0, 40).map((e) => {
      const t = teams[e.player];
      const reject = e.rejected || e.source === "bot" || e.source === "order"
        || /^(bot code rejected|bot rejected|orders? rejected|dropped orders|orders dropped)/i.test(e.text || "");
      const c = reject ? "var(--bad)" : (t ? t.color : "#777");
      const n = t ? t.name : "Arena";
      const kind = reject ? (e.source || "reject") : e.kind;
      return `<div class="ev${reject ? " reject" : ""}" style="--c:${c}"><small>${fmt(e.t)} · ${n} · ${kind}</small><br>${e.text}</div>`;
    }).join("");
  }

  startArena((d) => {
    snap = d;
    $("clock").textContent = fmt(d.t);
    $("match").textContent = "match " + (d.match || "A") + " · " + (d.status || "running");
    standings(d);
    ticker(d);
    feed(d);
    ready();
  });
})();
