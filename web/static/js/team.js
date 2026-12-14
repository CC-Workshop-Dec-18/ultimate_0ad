(function () {
  let snap = null;
  loopMinimap("map", () => snap, { fog: true });

  function scoreboard(s) {
    const rows = s.scoreboard || [];
    $("score").innerHTML =
      '<span class="k"></span><span class="k">Team</span><span class="k">Army</span><span class="k">Pop</span>' +
      rows.map((r) => {
        const mil = r.hidden || r.military == null ? "?" : r.military;
        const pop = r.hidden || r.pop == null ? "?" : r.pop;
        const mark = r.state && r.state !== "active" ? " (" + r.state + ")" : "";
        return `<span class="sw" style="background:${r.color}"></span><span>${r.name}${mark}</span><span>${mil}</span><span>${pop}</span>`;
      }).join("");
  }

  function resources(me) {
    const res = me.res || {};
    $("res").innerHTML = ["food", "wood", "stone", "metal"].map((k) =>
      `<div><b>${Math.round(res[k] || 0)}</b><span>${k}</span></div>`
    ).join("");
    $("phase").textContent = (me.phase || "") + " · pop " + (me.pop || 0) + "/" + (me.popLimit || 0);
  }

  function bot(b) {
    if (!b) { $("bot").innerHTML = "<div>no bot</div>"; return; }
    $("bot").innerHTML =
      `<div><span class="k">sha</span><br><code>${b.sha || "—"}</code></div>` +
      `<div><span class="k">status</span><br><span class="tag ${b.status}">${b.status}</span></div>` +
      `<div><span class="k">last reload</span><br>t ${fmt(b.loaded_at || 0)}</div>` +
      `<div><span class="k">budget</span><br>${Math.round(b.budget_ms || 0)} / ${b.budget_limit_ms || 150} ms</div>` +
      (b.error ? `<div class="err">${b.error}</div>` : "");
  }

  function diplomacy(s) {
    const dip = s.diplomacy || {};
    const rows = (s.scoreboard || []).filter((r) => r.hidden);
    $("dip").innerHTML = rows.map((r) => {
      const st = dip[String(r.player)] || dip[r.player] || "enemy";
      return `<div class="row"><span class="sw" style="background:${r.color}"></span><span>${r.name}</span><span class="tag ${st}">${st}</span></div>`;
    }).join("") || "<div class='k'>no other teams</div>";
  }

  function isReject(e) {
    if (e.rejected || e.source === "bot" || e.source === "order") return true;
    return /^(bot code rejected|bot rejected|orders? rejected|dropped orders|orders dropped)/i.test(e.text || "");
  }

  function feed(s) {
    const items = s.feed || [];
    $("feed").innerHTML = items.slice(0, 60).map((e) => {
      const color = isReject(e) ? "var(--bad)" : ((s.scoreboard || []).find((r) => r.player === e.player)?.color || "#555");
      const kind = isReject(e) ? (e.source || "reject") : e.kind;
      return `<div class="ev${isReject(e) ? " reject" : ""}" style="--c:${color}"><small>${fmt(e.t)} · ${kind}</small><br>${e.text}</div>`;
    }).join("");
  }

  startArena((d) => {
    snap = d;
    const me = d.me || {};
    $("who").innerHTML = `<span class="sw" style="background:${(d.scoreboard||[]).find(r=>!r.hidden)?.color||'#D9561F'}"></span> ${me.team || ""}`;
    $("clock").textContent = "game time " + fmt(d.t);
    scoreboard(d);
    resources(me);
    bot(d.bot);
    diplomacy(d);
    feed(d);
    $("feedtitle").textContent = (me.team || "team") + " feed";
    ready();
  });
})();
