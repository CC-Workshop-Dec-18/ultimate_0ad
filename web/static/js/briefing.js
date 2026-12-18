(function (g) {
  function renderBriefing(b) {
    const e = escHtml;
    const list = (items, cls) => items.length ? `<ul class="blist ${cls}">${items.map((i) => `<li>${e(i.text)}</li>`).join("")}</ul>` : '<p class="k">Nothing notable.</p>';
    return `<h2>Round ${b.round} briefing <span class="k">· ${b.rank} of ${b.field_size}</span></h2>
      <p class="bsum">${e(b.summary)}</p>
      <div class="bgrid">
        <div><h3 class="ok">What worked</h3>${list(b.worked, "ok")}</div>
        <div><h3 class="bad">What did not</h3>${list(b.didnt, "bad")}</div>
        <div><h3 class="hint">Efficiency hints</h3>${list(b.hints, "hint")}</div>
      </div>
      <table class="htable bm"><thead><tr><th>Versus the field</th><th>You</th><th>Median</th><th>Rank</th><th>Best</th></tr></thead>
      <tbody>${b.metrics.map((m) => `<tr><td>${e(m.label)}</td><td>${m.value}</td><td>${m.field_median}</td><td>${m.rank}/${m.of}</td><td>${m.best_value}</td></tr>`).join("")}</tbody></table>
      <p class="k note">Built from match stats only. JSON for your agent: <code>/api/history/briefing?team=${e(g.ARENA_ROLE === "team" && g.ARENA_KEY ? g.ARENA_KEY : "<slug>")}</code></p>`;
  }
  g.renderBriefing = renderBriefing;
})(window);
