(function () {
  const parts = location.pathname.split("/").filter(Boolean); // history, key, [match|team, id]
  const KEY = parts[1] || "";
  const route = parts[2] || "list";
  const arg = decodeURIComponent(parts[3] || "");
  const app = document.getElementById("app");
  const e = escHtml;
  const base = "/history/" + KEY;
  const RES = [["food", "Food", "#C45C26"], ["wood", "Wood", "#6B8F3A"], ["stone", "Stone", "#A8A49A"], ["metal", "Metal", "#C9A227"]];

  async function api(path) {
    const r = await fetch("/api/history/" + path, { headers: { "Authorization": "Bearer " + KEY } });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || r.status);
    return r.json();
  }
  const dur = (s) => fmtClock(s || 0);
  const ord = (n) => n + (["th", "st", "nd", "rd"][(n % 100 - 20) % 10] || ["th", "st", "nd", "rd"][n % 100] || "th");
  const sw = (c) => `<span class="sw" style="background:${e(c)}"></span>`;
  const link = (path, text) => `<a href="${base}${path}">${text}</a>`;
  // `maps/random/mainland` -> `Mainland`
  const mapName = (path) => { const leaf = String(path || "").split("/").pop().replace(/_/g, " "); return leaf ? leaf[0].toUpperCase() + leaf.slice(1) : ""; };
  // Past matches | Tournament: the two history views, one tap apart.
  const viewTabs = (on) => `<nav class="chiprow htabs" aria-label="History views">
    <a class="chip ${on === "list" ? "on" : ""}" href="${base}" ${on === "list" ? 'aria-current="page"' : ""}>Past matches</a>
    <a class="chip ${on === "tournament" ? "on" : ""}" href="${base}/tournament" ${on === "tournament" ? 'aria-current="page"' : ""}>Tournament</a></nav>`;
  const CIV_NAMES = { athen: "Athenians", brit: "Britons", cart: "Carthaginians", gaul: "Gauls", germ: "Germans", han: "Han Chinese",
    iber: "Iberians", kush: "Kushites", mace: "Macedonians", maur: "Mauryas", pers: "Persians", ptol: "Ptolemies", rome: "Romans",
    sele: "Seleucids", spart: "Spartans" };
  const teamLink = (slug, name, color) => link("/team/" + encodeURIComponent(slug), `${sw(color)}${e(name)}`);

  // The header pill names the view (not the viewer's role).
  const VIEW_LABEL = { list: "Past matches", tournament: "Tournament", season: "Tournament", match: "Match", team: "Team" };
  function nav() {
    document.getElementById("who").textContent = VIEW_LABEL[route] || "Past matches";
    document.title = "Arena — " + (VIEW_LABEL[route] || "Past matches");
  }
  function revealBadge(revealed) {
    const r = document.getElementById("reveal");
    r.className = "live";
    r.textContent = "Everything is revealed after each match";
  }

  // Teams of people: the team that played a slot (from the server's `people` map); the nation is secondary.
  function personName(people, s) {
    const p = (people || {})[s.slug];
    return p && p.name ? p.name : s.name;
  }
  function nationTag(people, s) {
    const shown = personName(people, s);
    return String(shown).toLowerCase() === String(s.slug).toLowerCase() ? "" : ` <small class="k">${e(s.slug)}</small>`;
  }

  function chips(res) {
    return `<div class="res compact">${RES.map(([k, l]) => `<div class="reschip ${k}"><span class="k">${l}</span><b>${res[k]}</b></div>`).join("")}</div>`;
  }

  /* ---------- match list ---------- */
  async function listView() {
    const d = await api("matches");
    nav(d.viewer, d.me);
    revealBadge(d.revealed);
    const q = new URLSearchParams(location.search);
    const f = { round: q.get("round") || "all", team: q.get("team") || "all", won: q.get("won") === "1" };
    const rounds = [...new Set(d.matches.map((m) => m.round).filter((r) => r != null))].sort((a, b) => b - a);
    const teams = new Map();
    d.matches.forEach((m) => m.standings.forEach((s) => teams.set(s.slug, s)));
    function sync() {
      const n = new URLSearchParams();
      if (f.round !== "all") n.set("round", f.round);
      if (f.team !== "all") n.set("team", f.team);
      if (f.won && f.team !== "all") n.set("won", "1");
      history.replaceState(null, "", location.pathname + (n.toString() ? "?" + n : ""));
    }
    function pass(m) {
      if (f.round !== "all" && String(m.round) !== f.round) return false;
      if (f.team !== "all") {
        const s = m.standings.find((x) => x.slug === f.team);
        if (!s && m.status === "ended") return false;
        if (f.won && !(s && s.result === "win")) return false;
      }
      return true;
    }
    function paint() {
      sync();
      const rows = d.matches.filter(pass);
      app.innerHTML = `
        <section class="hhead">
          ${viewTabs("list")}
          <h2>Past matches</h2>
          <p class="k note">Every ended match with all teams' results and stats. Everything is revealed after each match: open its <a href="/rounds">round</a> for every team's bot code.</p>
          <div class="filters">
            <div class="chiprow" role="group" aria-label="Round">
              <button type="button" class="chip ${f.round === "all" ? "on" : ""}" data-r="all">All rounds</button>
              ${rounds.map((r) => `<button type="button" class="chip ${f.round === String(r) ? "on" : ""}" data-r="${r}">Round ${r}</button>`).join("")}
            </div>
            <div class="chiprow">
              <label class="sel"><span class="k">Team</span>
                <select id="fteam"><option value="all">All teams</option>${[...teams.values()].sort((a, b) => a.name.localeCompare(b.name)).map((t) => `<option value="${e(t.slug)}" ${f.team === t.slug ? "selected" : ""}>${e(t.name)}</option>`).join("")}</select></label>
              ${f.team !== "all" ? `<button type="button" class="chip ${f.won ? "on" : ""}" id="fwon">Wins only</button>` : ""}
              <span class="k count">${rows.length} match${rows.length === 1 ? "" : "es"}</span>
            </div>
          </div>
        </section>
        <section class="mlist">${rows.length ? rows.map(card).join("") : '<p class="k">No matches fit these filters.</p>'}</section>`;
      app.querySelectorAll("[data-r]").forEach((b) => b.addEventListener("click", () => { f.round = b.dataset.r; paint(); }));
      document.getElementById("fteam").addEventListener("change", (ev) => { f.team = ev.target.value; if (f.team === "all") f.won = false; paint(); });
      const w = document.getElementById("fwon");
      if (w) w.addEventListener("click", () => { f.won = !f.won; paint(); });
    }
    function card(m) {
      const live = m.status !== "ended";
      const win = m.standings.find((s) => s.placement === 1);
      return `<a class="mcard ${live ? "live" : ""}" href="${live ? "/live" : base + "/match/" + encodeURIComponent(m.id)}"${live ? ' title="Playing now: watch it live"' : ""}>
        <div class="mc-top"><span class="rnd">Round ${m.round == null ? "–" : m.round}</span><b>${e(m.id)}</b>
          <span class="k">${e(mapName(m.map))}</span>
          ${win ? `<span class="mc-win">${sw(win.color)}<b>${e(win.name)}</b> <span class="k">won</span></span>` : ""}
          <span class="mc-dur">${live ? '<span class="tag live">Playing · watch live</span>' : dur(m.duration_s)}</span></div>
        <div class="mc-grid">${m.standings.map((s) => `
          <div class="mc-team ${s.slug === d.me ? "me" : ""} ${s.slug === f.team ? "pick" : ""}" style="--c:${e(s.color)}">
            <span class="pl">${s.placement}</span><span class="nm">${e(personName(m.people, s))}${nationTag(m.people, s)}</span>
            <span class="st2"><b>${s.kills}</b>/${s.losses} K/L · ${s.gathered} res</span>
          </div>`).join("")}</div>
      </a>`;
    }
    paint();
  }

  /* ---------- tournament stats ---------- */
  async function seasonView() {
    const d = await api("tournament");
    nav(d.viewer, d.me);
    revealBadge(d.revealed);
    const S = d.tournament;
    const by = (slug) => S.teams.find((t) => t.slug === slug);
    const listLink = (qs, text, cls) => `<a class="cell ${cls || ""}" href="${base}?${qs}">${text}</a>`;
    const cols = [
      ["wins", "Wins", (t) => listLink("team=" + t.slug + "&won=1", `<b>${t.wins}</b>/${t.matches}`)],
      ["kd", "K/D", (t) => listLink("team=" + t.slug, `<b>${t.kd.toFixed(2)}</b> <small>${t.kills}/${t.losses}</small>`)],
      ["food", "Food", (t) => listLink("team=" + t.slug, Math.round(t.avg_food), "food")],
      ["wood", "Wood", (t) => listLink("team=" + t.slug, Math.round(t.avg_wood), "wood")],
      ["stone", "Stone", (t) => listLink("team=" + t.slug, Math.round(t.avg_stone), "stone")],
      ["metal", "Metal", (t) => listLink("team=" + t.slug, Math.round(t.avg_metal), "metal")],
      ["army", "Army", (t) => listLink("team=" + t.slug, Math.round(t.avg_army))],
      ["pop", "Pop", (t) => listLink("team=" + t.slug, Math.round(t.avg_pop))],
      ["ccd", "CC taken", (t) => listLink("team=" + t.slug, t.cc_destroyed)],
      ["ccl", "CC lost", (t) => listLink("team=" + t.slug, t.cc_lost)],
    ];
    const metrics = [
      ["mean_placement", "Placement (lower is better)"], ["wins", "Wins"], ["kd", "K/D"], ["kills", "Kills"], ["gathered", "Resources gathered"], ["army", "Army"], ["pop", "Population"],
    ];
    let metric = "gathered";
    app.innerHTML = `
      <section class="hhead">
        ${viewTabs("tournament")}
        <h2>Tournament</h2>
        <p class="k note">${S.matches} ended match${S.matches === 1 ? "" : "es"} across ${S.rounds.length} round${S.rounds.length === 1 ? "" : "s"}. Averages are per match; tap any number to see the matches behind it. The ranking is on <a href="/standings">Standings</a>.</p>
      </section>
      ${S.teams.length ? `
      <div class="card"><h2>Team stats <span class="k">per match, A to Z (the ranking is on Standings)</span></h2>
        <div class="tablewrap"><table class="htable season">
          <thead><tr><th class="stick">Team</th>${cols.map(([k, l]) => `<th class="${k}">${l}</th>`).join("")}</tr></thead>
          <tbody>${[...S.teams].sort((a, b) => a.name.localeCompare(b.name)).map((t) => `<tr class="${t.slug === d.me ? "me" : ""}">
            <td class="stick"><a href="${base}/team/${encodeURIComponent(t.slug)}">${sw(t.color)}${e(t.name)}</a></td>
            ${cols.map(([, , fn]) => `<td>${fn(t)}</td>`).join("")}</tr>`).join("")}</tbody></table></div>
      </div>
      <div class="card chartcard2"><h2>Per-round trend</h2>
        <div class="chiprow" id="mtabs">${metrics.map(([k, l]) => `<button type="button" class="chip ${metric === k ? "on" : ""}" data-m="${k}">${l}</button>`).join("")}</div>
        <div id="trend"></div><div id="tleg" class="legend-h"></div>
        <p class="k note">Click a team in the legend to open its rounds.</p>
      </div>` : '<div class="card"><p class="k">No match has ended yet. Stats appear here after the first one.</p></div>'}`;
    if (!S.teams.length) return;
    const val = { mean_placement: (r) => r.mean_placement, wins: (r) => r.wins, kd: (r) => r.kd, kills: (r) => r.kills, gathered: (r) => r.gathered, army: (r) => r.army, pop: (r) => r.pop };
    function draw() {
      document.querySelectorAll("#mtabs [data-m]").forEach((b) => b.classList.toggle("on", b.dataset.m === metric));
      const lines = S.teams.map((t) => ({
        key: t.slug, label: t.name, color: t.color, dim: !!d.me && t.slug !== d.me,
        points: S.trend.filter((r) => r.slug === t.slug).map((r) => [r.round, val[metric](r)]),
      }));
      const host = document.getElementById("trend");
      host.innerHTML = "";
      host.appendChild(lineChart(lines, { title: metric, xfmt: (v) => "R" + Math.round(v), discrete: true, decimals: metric === "kd" || metric === "mean_placement" ? 1 : 0 }));
      document.getElementById("tleg").innerHTML = S.teams.map((t) => `<a href="${base}/team/${encodeURIComponent(t.slug)}" class="lg"><i style="background:${e(t.color)}"></i>${e(t.name)}</a>`).join("");
    }
    document.querySelectorAll("#mtabs [data-m]").forEach((b) => b.addEventListener("click", () => { metric = b.dataset.m; draw(); }));
    draw();
  }

  /* ---------- match retro ---------- */
  async function matchView() {
    const d = await api("match/" + encodeURIComponent(arg));
    nav(d.viewer, d.me);
    revealBadge(d.revealed);
    const m = d.match;
    const H = d.highlights || {};
    const teams = m.results || [];
    if (!teams.length) {
      app.innerHTML = `<section class="hhead"><a class="back" href="${base}">‹ Past matches</a><h2>Round ${m.round == null ? "–" : m.round} · match ${e(m.id)}</h2></section>
        <div class="card"><h2>Still playing</h2><p>This match is on now. Its results, charts and key moments open here when it ends.</p><p><a href="/live">Watch it live</a></p></div>`;
      return;
    }
    const hl = (label, who, suffix) => `<div class="hlbox"><span class="k">${label}</span>${who ? `<b>${sw(who.color)}${e(who.name)}</b>${label === "Winner" ? "" : `<small>${who.value}${suffix}</small>`}` : `<b>${suffix}</b>`}</div>`;
    const color = Object.fromEntries(teams.map((t) => [t.slug, t.color]));
    const name = Object.fromEntries(teams.map((t) => [t.slug, t.name]));
    const metric = (f) => teams.map((t) => ({ key: t.slug, label: t.name, color: t.color, dim: t.slug !== d.me && d.me, points: (m.series[t.slug] || []).map((p) => [p.t, f(p)]) }));
    let focus = d.me && color[d.me] ? d.me : teams[0].slug;
    const tabs = [
      ["res", "Resources"], ["army", "Army size"], ["kills", "Kills"], ["pop", "Population"], ["gath", "Total gathered"],
    ];
    let tab = "res";

    app.innerHTML = `
      <section class="hhead">
        <a class="back" href="${base}">‹ Past matches</a>
        <h2>Round ${m.round == null ? "–" : m.round} · match ${e(m.id)}</h2>
        <p class="k note">${e(mapName(m.map))} · ${teams.length} teams</p>
        <div class="hl" aria-label="Match summary">
          ${hl("Winner", H.winner, "")}
          ${hl("Duration", null, dur(m.duration_s))}
          ${hl("Top killer", H.top_killer, " kills")}
          ${hl("Top gatherer", H.top_gatherer, " res")}
        </div>
      </section>
      <div class="retro">
        <div class="card chartcard">
          <div class="chiprow" id="tabs" role="tablist"></div>
          <div id="pick" class="chiprow pick"></div>
          <div id="chart"></div>
          <div id="legend" class="legend-h"></div>
        </div>
        <aside class="standcol">
          <div class="card"><h2>Final standings</h2><div class="standings" id="stand"></div></div>
          <div class="card"><h2>Key events</h2><ol class="killfeed hist-events" id="events"></ol></div>
        </aside>
      </div>`;

    function drawTabs() {
      document.getElementById("tabs").innerHTML = tabs.map(([k, l]) => `<button type="button" class="chip ${tab === k ? "on" : ""}" data-t="${k}">${l}</button>`).join("");
      document.querySelectorAll("#tabs [data-t]").forEach((b) => b.addEventListener("click", () => { tab = b.dataset.t; drawTabs(); drawChart(); }));
      const pick = document.getElementById("pick");
      pick.style.display = tab === "res" ? "" : "none";
      pick.innerHTML = tab === "res" ? teams.map((t) => `<button type="button" class="chip ${focus === t.slug ? "on" : ""}" data-f="${e(t.slug)}">${sw(t.color)}${e(t.name)}</button>`).join("") : "";
      pick.querySelectorAll("[data-f]").forEach((b) => b.addEventListener("click", () => { focus = b.dataset.f; drawTabs(); drawChart(); }));
    }
    function drawChart() {
      const host = document.getElementById("chart");
      host.innerHTML = "";
      let ch;
      if (tab === "res") {
        const pts = m.series[focus] || [];
        ch = lineChart(RES.map(([k, l, c]) => ({ key: k, label: l, color: c, points: pts.map((p) => [p.t, p[k]]) })), { stacked: true, title: "Resources gathered by type, " + name[focus] });
        document.getElementById("legend").innerHTML = RES.map(([k, l, c]) => `<span><i style="background:${c}"></i>${l}</span>`).join("") + `<span class="k">cumulative gathered, ${e(name[focus])}</span>`;
      } else {
        const f = { army: (p) => p.army, kills: (p) => p.kills, pop: (p) => p.pop, gath: (p) => p.food + p.wood + p.stone + p.metal }[tab];
        ch = lineChart(metric(f), { title: tabs.find((x) => x[0] === tab)[1] });
        document.getElementById("legend").innerHTML = teams.map((t) => `<span><i style="background:${t.color}"></i>${e(t.name)}</span>`).join("");
      }
      host.appendChild(ch);
    }
    document.getElementById("stand").innerHTML = teams.map((t) => `
      <div class="st ${t.slug === d.me ? "me" : ""}">
        <div class="st-top"><span class="rank">${t.placement}</span>${sw(t.color)}<b>${link("/team/" + encodeURIComponent(t.slug), e(personName(d.people, t)))}</b>
          <small>${e(CIV_NAMES[t.civ] || t.civ || "")}</small><span class="res-tag ${e(t.result)}">${e(t.result)}</span></div>
        ${(d.people || {})[t.slug] ? `<div class="k">${e(((d.people || {})[t.slug].members || []).join(", "))}</div>` : ""}
        ${chips(t)}
        <div class="st-force">
          <span class="bit">${t.kills} killed</span><span class="bit">${t.losses} lost</span>
          <span class="bit">pop ${t.pop_peak}</span><span class="bit">army ${t.army_peak}</span>
          <span class="bit">${t.cc_destroyed} CC taken</span><span class="bit">${t.cc_lost} CC lost</span>
        </div>
        ${t.bot_sha ? `<div class="st-stats k">bot <code>${e(t.bot_sha)}</code></div>` : ""}
      </div>`).join("");
    document.getElementById("events").innerHTML = m.events.length ? m.events.map((ev) => {
      const c = ev.team ? color[ev.team] : "#D9561F";
      const icon = ev.kind === "admin" ? "crown" : ev.kind === "diplomacy" ? "dip" : "sword";
      return `<li class="kf" style="--c:${e(c || "#D9561F")}"><span class="kf-time">${dur(ev.t)}</span>${eventIcon(icon)}<span>${e(ev.text)}</span></li>`;
    }).join("") : '<li class="k">No key events recorded.</li>';
    drawTabs();
    drawChart();
  }
  function eventIcon(kind) {
    if (kind === "crown") return '<svg class="kf-ico crown" viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" d="M2 12.5h12v1.5H2zm1-1.2 2.4-5.2 2.1 3.2L8 5.2l.5 4.1 2.1-3.2 2.4 5.2z"/></svg>';
    if (kind === "dip") return '<svg class="kf-ico" viewBox="0 0 16 16" aria-hidden="true"><path fill="#9AA0A6" d="M8 1 10 6l5 .5-3.8 3.3L12.4 15 8 12.2 3.6 15l1.2-5.2L1 6.5 6 6z"/></svg>';
    return '<svg class="kf-ico sword" viewBox="0 0 16 16" aria-hidden="true"><path fill="currentColor" d="M13.8 1.2 9.2 5.8l1 1 4.6-4.6-1-1zM8.4 6.6 3.2 11.8H1.4L1 15l3.2-.4v-1.8l5.2-5.2-1-1z"/></svg>';
  }

  /* ---------- team across rounds ---------- */
  async function teamView() {
    let d;
    try {
      d = await api("team/" + encodeURIComponent(arg));
    } catch (err) {
      const nation = arg ? arg[0].toUpperCase() + arg.slice(1) : "This team";
      app.innerHTML = `<section class="hhead"><a class="back" href="${base}">‹ Past matches</a><h2>${e(nation)}</h2></section>
        <div class="card"><p>${e(nation)} has no ended match yet. Its rounds, kills and resources appear here after its first match.</p>
        <p><a href="/team/${encodeURIComponent(arg)}">Team page</a> · <a href="/live">Watch the match live</a></p></div>`;
      return;
    }
    nav(d.viewer, d.me);
    revealBadge(d.revealed);
    const t = d.team;
    const own = d.me === t.slug;
    const xr = (v) => "R" + Math.round(v);
    const placementLine = lineChart([{ key: "p", label: "Mean placement (lower is better)", color: t.color, points: t.rounds.map((r) => [r.round, r.metrics.placement.value]) }], { title: "placement", xfmt: xr, discrete: true });
    const rows = (k) => t.rounds.map((r) => [r.round, r.metrics[k].value]);
    const field = (k) => t.rounds.map((r) => [r.round, r.metrics[k].field_median]);
    const cmp = (k, label) => lineChart([
      { key: "f", label: "Field median", color: "#8A8F98", dim: true, points: field(k) },
      { key: "m", label: t.name, color: t.color, points: rows(k) }], { title: label, xfmt: xr, discrete: true });
    app.innerHTML = `
      <section class="hhead teamhead" style="--c:${e(t.color)}">
        <a class="back" href="${base}">‹ Past matches</a>
        <h2>${sw(t.color)}${e(t.name)} <small class="k">${e(CIV_NAMES[t.civ] || t.civ || "")}${own ? " · your team" : ""}</small></h2>
        <p class="k note">${t.rounds.length} round${t.rounds.length === 1 ? "" : "s"} · ${t.matches.length} match${t.matches.length === 1 ? "" : "es"}.</p>
      </section>
      ${own ? '<section class="card briefing" id="brief"><h2>Round briefing</h2><p class="k">Loading…</p></section>' : ""}
      <div class="trend">
        <div class="card"><h2>Placement by round <span class="k">(1 = best)</span></h2><div id="c1"></div></div>
        <div class="card"><h2>Kills per match vs field</h2><div id="c2"></div></div>
        <div class="card"><h2>Resources gathered per match vs field</h2><div id="c3"></div></div>
      </div>
      <div class="card"><h2>Rounds</h2><div class="tablewrap"><table class="htable">
        <thead><tr><th>Round</th><th>Rank</th><th>Wins</th><th>Kills</th><th>Lost</th><th>Gathered</th><th>Pop</th><th>Army</th></tr></thead>
        <tbody>${t.rounds.map((r) => `<tr><td>${r.round}</td><td>${r.rank}/${r.of}</td><td>${r.wins}/${r.matches}</td>
          ${["kills", "losses", "gathered", "pop_peak", "army_peak"].map((k) => `<td>${r.metrics[k].value}<small class="k"> (${ord(r.metrics[k].rank)})</small></td>`).join("")}</tr>`).join("")}</tbody></table></div></div>
      <div class="card"><h2>Matches</h2><div class="tablewrap"><table class="htable">
        <thead><tr><th>Match</th><th>Round</th><th>Place</th><th>Result</th><th>Kills</th><th>Lost</th><th>Gathered</th>${own || d.revealed || d.viewer !== "team" ? "<th>Bot</th>" : ""}</tr></thead>
        <tbody>${t.matches.map((m) => `<tr><td>${link("/match/" + encodeURIComponent(m.match_id), e(m.match_id))}</td><td>${m.round == null ? "–" : m.round}</td>
          <td>${m.placement}/${m.of}</td><td><span class="res-tag ${e(m.result)}">${e(m.result)}</span></td><td>${m.kills}</td><td>${m.losses}</td><td>${m.gathered}</td>
          ${own || d.revealed || d.viewer !== "team" ? `<td><code>${e(m.bot_sha || "")}</code></td>` : ""}</tr>`).join("")}</tbody></table></div></div>`;
    document.getElementById("c1").appendChild(placementLine);
    document.getElementById("c2").appendChild(cmp("kills", "kills"));
    document.getElementById("c3").appendChild(cmp("gathered", "gathered"));
    if (own) briefing(document.getElementById("brief"));
  }

  async function briefing(host) {
    try {
      const b = await api("briefing");
      host.innerHTML = renderBriefing(b);
    } catch (err) {
      host.innerHTML = '<h2>Round briefing</h2><p class="k">Available after the first round ends.</p>';
    }
  }
  const views = { list: listView, tournament: seasonView, season: seasonView, match: matchView, team: teamView };
  (views[route] || listView)().catch((err) => {
    app.innerHTML = `<div class="card"><h2>Not available</h2><p>${e(err.message)}.</p><p>${link("", "Back to past matches")}</p></div>`;
  });
})();
