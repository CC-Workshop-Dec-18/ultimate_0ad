(function () {
  let snap = null;
  loopMinimap("map", () => snap, { fog: true, frame: "civic" });
  if (window.ArenaFullView) ArenaFullView.attach({ canvasId: "map", getSnap: () => snap, mode: "team", slug: decodeURIComponent(location.pathname.split("/").filter(Boolean)[1] || "") });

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

  function killfeed(s) {
    const me = s.me || {};
    paintKillfeed($("killfeed"), s, { mine: { player: me.player, team: me.team, name: me.team, civ: me.civ } });
  }

  function bot(b) {
    if (!b) { $("bot").innerHTML = "<div>no bot</div>"; return; }
    $("bot").innerHTML =
      `<div><span class="k">bot</span><br><code title="${esc(b.sha || "")}">${esc((b.sha || "—").slice(0, 12))}</code></div>` +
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

  function feed(s) {
    paintHistory($("feed"), s);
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

  let samples = [];
  function stuck(me, t) {
    const box = $("stuck"), check = window.arenaStuck;
    if (!box || !check) return;
    const stock = Object.values(me.res || {}).reduce((a, b) => a + (Number(b) || 0), 0);
    samples = check.addSample(samples, { t: Number(t) || 0, pop: me.pop || 0, cap: me.popLimit || 0, stock });
    const warnings = check.stuckWarnings(samples);
    box.hidden = !warnings.length;
    box.innerHTML = warnings.map((w) => `<div>${esc(w)}</div>`).join("") +
      (warnings.length ? `<div class="k">Say how to fix it in your next prompt; your engineer also gets this warning.</div>` : "");
  }

  startArena((d) => {
    snap = d;
    const me = d.me || {};
    if (me.team && window.ArenaNav) document.title = window.ArenaNav.nationName(me.team) + " · Arena";
    $("who").innerHTML = `<span class="sw" style="background:${(d.scoreboard||[]).find(r=>!r.hidden)?.color||'#D9561F'}"></span> ${esc((window.ArenaNav ? window.ArenaNav.nationName(me.team) : me.team) || "")}`;
    const map = (d.map && d.map.name) || "";
    $("clock").textContent = (map ? map + " · " : "") + "game time " + fmt(gameTime(d));
    const pop = (me.pop || 0) + "/" + (me.popLimit || 0);
    $("phase").textContent = (me.phase || "village") + " age · population " + pop;
    stuck(me, gameTime(d));
    renderResources($("res"), me.res, resourceLabels(d));
    renderForce($("force"), d.force, "No units yet");
    seen(d);
    renderLegend($("legend"), d);
    scoreboard(d);
    bot(d.bot);
    diplomacy(d);
    killfeed(d);
    feed(d);
    ready();
  });
})();
