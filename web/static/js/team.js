(function () {
  let snap = null;
  loopMinimap("map", () => snap, { fog: true, frame: "civic" });

  function scoreboard(s) {
    const rows = s.scoreboard || [];
    $("score").innerHTML =
      '<span class="k"></span><span class="k">Team</span><span class="k">Army</span><span class="k">Pop</span>' +
      rows.map((r) => {
        const mil = r.hidden || r.military == null ? "?" : r.military;
        const pop = r.hidden || r.pop == null ? "?" : r.pop;
        const mark = r.state && r.state !== "active" ? " (" + r.state + ")" : "";
        return `<span class="sw" style="background:${r.color}"></span><span>${esc(r.name)}${mark}</span><span>${mil}</span><span>${pop}</span>`;
      }).join("");
  }

  function isReject(e) {
    return isRejectFeed(e);
  }

  function killfeed(s) {
    const me = s.me || {};
    paintKillfeed($("killfeed"), s, { mine: { player: me.player, team: me.team, name: me.team, civ: me.civ } });
  }

  function bot(b) {
    if (!b) { $("bot").innerHTML = "<div>no bot</div>"; return; }
    $("bot").innerHTML =
      `<div><span class="k">commit</span><br><code>${esc(b.sha || "—")}</code></div>` +
      `<div><span class="k">status</span><br><span class="tag ${b.status}">${esc(b.status)}</span></div>` +
      `<div><span class="k">last reload</span><br>game time ${fmt(b.loaded_at || 0)}</div>` +
      `<div><span class="k">think time</span><br>${Math.round(b.budget_ms || 0)} / ${b.budget_limit_ms || 150} ms</div>` +
      (b.error ? `<div class="err">${esc(b.error)}</div>` : "");
  }

  function diplomacy(s) {
    const dip = s.diplomacy || {};
    const rows = (s.scoreboard || []).filter((r) => r.hidden);
    $("dip").innerHTML = rows.map((r) => {
      const st = dip[String(r.player)] || dip[r.player] || "enemy";
      return `<div class="row"><span class="sw" style="background:${r.color}"></span><span>${esc(r.name)}</span><span class="tag ${st}">${st}</span></div>`;
    }).join("") || "<div class='k'>no other teams</div>";
  }

  let feedKey = "";
  function feed(s) {
    const items = (s.feed || []).slice(0, 60);
    const key = items.map((e) => e.t + ":" + e.text).join("|");
    if (key === feedKey) return;
    feedKey = key;
    $("feed").innerHTML = items.map((e) => {
      const color = isReject(e) ? "var(--bad)" : ((s.scoreboard || []).find((r) => r.player === e.player)?.color || "#555");
      const kind = isReject(e) ? (e.source || "reject") : e.kind;
      return `<div class="ev${isReject(e) ? " reject" : ""}" style="--c:${color}"><small>${fmt(e.t)} · ${esc(kind)}</small><br>${esc(pluralSoldiers(e.text))}</div>`;
    }).join("");
  }

  function seen(s) {
    const nFog = s.fogged || 0;
    const lines = forceLines(s.seen);
    const el = $("seen");
    if (!lines.length && !nFog) {
      el.innerHTML = "<div class='k'>No enemies in sight</div>";
      return;
    }
    renderForce(el, s.seen, "No enemies in sight");
    if (nFog) {
      el.insertAdjacentHTML("beforeend",
        `<div class="force-row fogged"><i class="lg fogged"></i><b>${nFog}</b><span>Last seen in fog</span></div>`);
    }
  }

  startArena((d) => {
    snap = d;
    const me = d.me || {};
    $("who").innerHTML = `<span class="sw" style="background:${(d.scoreboard||[]).find(r=>!r.hidden)?.color||'#D9561F'}"></span> ${esc(me.team || "")}`;
    const map = (d.map && d.map.name) || "";
    $("clock").textContent = (map ? map + " · " : "") + "game time " + fmt(gameTime(d));
    const pop = (me.pop || 0) + "/" + (me.popLimit || 0);
    $("phase").textContent = (me.phase || "village") + " age · population " + pop;
    renderResources($("res"), me.res, resourceLabels(d));
    renderForce($("force"), d.force, "No units yet");
    seen(d);
    renderLegend($("legend"), d);
    scoreboard(d);
    bot(d.bot);
    diplomacy(d);
    killfeed(d);
    feed(d);
    $("feedtitle").textContent = (me.team || "team") + " feed";
    ready();
  });
})();
