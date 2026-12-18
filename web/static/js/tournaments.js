/* The tournament pages (Mason's walkthrough §1): /tournaments lists every tournament; /tournaments/<id>
   opens with the leaderboard, then charts across rounds, the rounds as an accordion (each opens its
   summary: prompts, stats, bots), then the teams. Reads /api/tournaments, /api/tournaments/<id> and
   /api/tournaments/<id>/rounds/<n>. Pure helpers are exported for node tests. */
(function (root) {
  const STATE = { live: "Live", setup: "Not started", finished: "Finished" };

  /** "39:36" from seconds; "1:02:03" past an hour. Pure. */
  function clock(seconds) {
    if (seconds == null || !isFinite(seconds)) return "—";
    const s = Math.max(0, Math.round(seconds));
    const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = String(s % 60).padStart(2, "0");
    return h ? `${h}:${String(m).padStart(2, "0")}:${r}` : `${m}:${r}`;
  }

  /** Wall minutes between two ISO times, as a clock ("6:03"); "" when one is missing. Pure. */
  function wallLength(started, ended) {
    const a = Date.parse(started || ""), b = Date.parse(ended || "");
    return isFinite(a) && isFinite(b) && b >= a ? clock((b - a) / 1000) : "";
  }

  /** The round heading line: "Persia won", how and how long. Pure. */
  function roundLine(row) {
    const winner = row.winner_name ? `${row.winner_name} won` : "No winner";
    const game = row.duration_s != null ? `${clock(row.duration_s)} game time` : "";
    return { winner, how: row.how || "", game, wall: wallLength(row.started_at, row.ended_at) };
  }

  /** The tournament id in a /tournaments/<id> path, or "". Pure. */
  function tournamentIdOf(pathname) {
    const parts = String(pathname || "").split("/").filter(Boolean);
    return parts[0] === "tournaments" && parts[1] ? decodeURIComponent(parts[1]) : "";
  }

  /** The team slug in a /tournaments/<id>/team/<slug> path, or "". Pure. */
  function teamOf(pathname) {
    const parts = String(pathname || "").split("/").filter(Boolean);
    return parts[0] === "tournaments" && parts[2] === "team" && parts[3] ? decodeURIComponent(parts[3]) : "";
  }

  /** The front page shows this tournament: the running (or set-up) one, else the newest. Pure. */
  function frontTournament(list) {
    const data = list || {};
    const all = data.tournaments || [];
    return (data.current && all.find((t) => t.id === data.current)) || all[0] || null;
  }

  /** "Round 1 of 2 · match playing" while it runs; "Round 8 of 20" (rounds played) once over. Pure. */
  function roundsWords(summary) {
    const s = summary || {};
    const of = s.rounds_planned ? ` of ${s.rounds_planned}` : "";
    if (s.state === "live" && s.current_round) {
      const doing = s.stage === "match" ? " · match playing" : s.stage === "review" ? " · review" : "";
      return `Round ${s.current_round}${of}${doing}`;
    }
    if (s.state === "setup") return `Not started${s.rounds_planned ? ` · ${s.rounds_planned} rounds` : ""}`;
    return s.rounds_planned ? `Round ${s.rounds_played || 0}${of}` : `${s.rounds_played || 0} rounds`;
  }

  /** "1st", "2nd", "3rd", "4th" … Pure. */
  function ordinal(n) {
    const v = Number(n);
    if (!isFinite(v) || v <= 0) return "—";
    const tens = v % 100, unit = v % 10;
    return v + (tens >= 11 && tens <= 13 ? "th" : unit === 1 ? "st" : unit === 2 ? "nd" : unit === 3 ? "rd" : "th");
  }

  const api = { clock, wallLength, roundLine, roundsWords, tournamentIdOf, teamOf, frontTournament, ordinal };
  if (typeof module === "object" && module.exports) { module.exports = api; return; }
  if (typeof document === "undefined") return;

  // ---- in the browser ---------------------------------------------------------------------------
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const num = (v) => (v == null ? "—" : Number(v).toLocaleString());
  const when = (iso) => {
    const t = Date.parse(iso || "");
    return isFinite(t) ? new Date(t).toLocaleString([], { weekday: "short", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }) : "";
  };
  const swatch = (color) => `<i class="sw" style="background:${esc(color || "#888")}"></i>`;
  const badge = (state) => `<span class="t-state ${esc(state)}">${esc(STATE[state] || state)}</span>`;

  // Every request gives up after 12 s: a page never waits forever on a stuck server.
  async function getJson(url, timeoutMs = 12000) {
    const controller = typeof AbortController === "function" ? new AbortController() : null;
    const timer = controller ? setTimeout(() => controller.abort(), timeoutMs) : 0;
    let response;
    try {
      response = await fetch(url, controller ? { signal: controller.signal } : undefined);
    } catch (error) {
      throw new Error(error && error.name === "AbortError" ? "the server took too long" : "the server could not be reached");
    } finally {
      clearTimeout(timer);
    }
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new Error(body.error || `HTTP ${response.status}`);
    }
    return response.json();
  }

  // ---- /tournaments -----------------------------------------------------------------------------

  function tournamentCard(t) {
    const rounds = t.state === "finished" ? (t.rounds_planned ? `${t.rounds_played} of ${t.rounds_planned} rounds` : `${t.rounds_played} round${t.rounds_played === 1 ? "" : "s"}`) : roundsWords(t);
    const lead = t.leader_name ? `${swatch(t.leader_color)}<b>${esc(t.leader_name)}</b> ${t.state === "finished" ? "won" : "leads"}` : `<span class="k">No round played yet</span>`;
    return `<a class="t-card ${esc(t.state)}" href="${esc(t.href)}">` +
      `<div class="t-card-top">${badge(t.state)}<span class="k">${esc(when(t.started_at))}</span></div>` +
      `<h2>${esc(t.name)}</h2><div class="t-card-lead">${lead}</div>` +
      `<div class="t-card-meta k">${esc(rounds)} · ${t.teams} teams</div>` +
      `<span class="t-card-go" aria-hidden="true">Open →</span></a>`;
  }

  /** ADMIN-INPLACE.md: after a re-render, "arena:rendered" lets the admin's in-place controls fill their slots again. */
  function announce(detail) {
    try { document.dispatchEvent(new CustomEvent("arena:rendered", { detail })); } catch (_) { /* old browser */ }
  }

  /** {data, changed}: livepoll.js (ETag, 304 when unchanged) when loaded, else a plain fetch. */
  async function liveJson(url) {
    if (root.ArenaLive) return root.ArenaLive.getJson(url);
    return { data: await getJson(url), changed: true };
  }

  /** Every 5 s while the tab is visible (and at once when it comes back); a plain interval without livepoll.js. */
  function poll(task, ms = 5000) {
    if (root.ArenaLive) return root.ArenaLive.every(ms, task);
    const timer = setInterval(() => { if (!document.hidden) task(); }, ms);
    return { run: task, stop() { clearInterval(timer); }, setEvery() {} };
  }

  async function listPage(box) {
    let shown = false;
    const refresh = async () => {
      try {
        const { data, changed } = await liveJson("/api/tournaments");
        if (shown && !changed) return;
        shown = true;
        const list = data.tournaments || [];
        box.innerHTML = list.length ? `<div class="t-cards">${list.map(tournamentCard).join("")}</div>`
          : `<p class="k">No tournament yet. The organiser starts one; it shows here as soon as it does.</p>`;
        announce({ page: "tournaments", tournaments: list, current: data.current });
      } catch (error) {
        if (!shown) box.innerHTML = `<p class="bad-note">Could not load the tournaments: ${esc(error.message)}. <a href="">Try again</a>.</p>`;
      }
    };
    await refresh();
    poll(refresh);  // state badges, new tournaments and renames show without a reload
  }

  // ---- /tournaments/<id> ------------------------------------------------------------------------

  const MEDAL = { 1: "gold", 2: "silver", 3: "bronze" };

  function placementPips(placements) {
    return placements.map((p, i) => `<span class="pip p${p <= 3 ? p : "n"}" title="Round ${i + 1}: ${ordinal(p)}">${p}</span>`).join("");
  }

  function leaderboard(rows, played) {
    if (!rows.length) return `<p class="k">No team has played yet.</p>`;
    const head = `<div class="lb-row lb-head" aria-hidden="true"><span class="lb-rank">#</span><span class="lb-team">Team</span>` +
      `<span class="lb-num lb-won">Rounds won</span><span class="lb-num">Points</span><span class="lb-num lb-kill">Infantry kills</span>` +
      `<span class="lb-num lb-kill">Civilian kills</span><span class="lb-num lb-kill">Civic centres</span></div>`;
    const body = rows.map((r) => {
      const medal = played ? (MEDAL[r.rank] || "") : "";
      return `<div class="lb-row ${medal}" role="row" style="--c:${esc(r.color || "#888")}">` +
        `<span class="lb-rank" role="cell">${played ? r.rank : ""}</span>` +
        `<span class="lb-team" role="cell"><a href="${esc(r.team_href)}">${esc(r.name)}</a>` +
        `<span class="lb-killline"><span>Infantry ${num(r.infantry_killed || 0)}</span> <span>Civilians ${num(r.civilians_killed || 0)}</span> <span>Civic centres ${num(r.civic_centres_destroyed || 0)}</span></span>` +
        `<span class="lb-pips">${placementPips(r.placements || [])}</span></span>` +
        `<span class="lb-num lb-won" role="cell" data-label="Rounds won"><b>${num(r.rounds_won)}</b></span>` +
        `<span class="lb-num" role="cell" data-label="Points">${num(r.points)}</span>` +
        `<span class="lb-num lb-kill" role="cell" data-label="Infantry">${num(r.infantry_killed || 0)}</span>` +
        `<span class="lb-num lb-kill" role="cell" data-label="Civilians">${num(r.civilians_killed || 0)}</span>` +
        `<span class="lb-num lb-kill" role="cell" data-label="Civic centres">${num(r.civic_centres_destroyed || 0)}</span></div>`;
    }).join("");
    return `<div class="lb" role="table" aria-label="Leaderboard">${head}${body}</div>`;
  }

  function legend(teams) {
    return `<div class="tc-legend" role="group" aria-label="Teams: tap one to pick it out">` +
      teams.map((t) => `<button type="button" data-slot="${esc(t.slot)}" aria-pressed="false">${swatch(t.color)}${esc(t.name)}</button>`).join("") + `</div>`;
  }

  function wireLegend(section) {
    const buttons = section.querySelectorAll(".tc-legend button");
    const focus = (slot) => {
      section.classList.toggle("tc-focus", !!slot);
      section.querySelectorAll(".tc-line").forEach((line) => line.classList.toggle("on", line.dataset.slot === slot));
    };
    let pinned = "";
    buttons.forEach((button) => {
      button.addEventListener("click", () => {
        pinned = pinned === button.dataset.slot ? "" : button.dataset.slot;
        buttons.forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.slot === pinned)));
        focus(pinned);
      });
      button.addEventListener("pointerenter", (event) => { if (event.pointerType !== "touch") focus(button.dataset.slot); });
      button.addEventListener("pointerleave", (event) => { if (event.pointerType !== "touch") focus(pinned); });
    });
  }

  function roundRow(row) {
    const line = roundLine(row);
    return `<details class="rd" data-round="${row.round}" id="round-${row.round}">` +
      `<summary><span class="rd-n">Round ${row.round}</span>` +
      `<span class="rd-win">${row.winner ? swatch(row.winner_color) : ""}${esc(line.winner)}</span>` +
      `<span class="rd-how k">${esc(line.how)}</span>` +
      `<span class="rd-len k">${esc(line.game)}${line.wall ? ` <span class="rd-wall">· ${esc(line.wall)} on the clock</span>` : ""}</span>` +
      `<span class="rd-chev" aria-hidden="true"></span></summary><div class="rd-body"><p class="k">Loading…</p></div></details>`;
  }

  function statGroups(groups) {
    return `<div class="rs-groups">` + groups.map((g) => `<div class="rs-group"><h5>${esc(g.title)}</h5><dl>` +
      g.stats.map((s) => `<dt>${esc(s.label)}</dt><dd>${num(s.value)}</dd>`).join("") + `</dl></div>`).join("") + `</div>`;
  }

  function promptBlock(prompt) {
    if (!prompt) return `<p class="k">No prompt recorded.</p>`;
    const words = root.ArenaPromptWords;
    const who = prompt.by ? `by ${esc(prompt.by)}${prompt.sent ? `, ${esc(when(prompt.sent))}` : ""}` : "";
    if (words && !prompt.text && prompt.played === "earlier prompt" && prompt.bot_round) return `<p class="k">${esc(words.noNewPromptWords(prompt.bot_round))}</p>`;
    if (words && prompt.text && prompt.prompt_bot) {
      return `<blockquote class="rs-prompt">${esc(prompt.text)}</blockquote><p class="k rs-by">${who}</p>` +
        `<p class="k rs-late">${esc(words.notPlayedWords(prompt.prompt_bot, words.previousBot(prompt.played, prompt.bot_round), when))}</p>`;
    }
    const played = prompt.played && prompt.played !== "prompt" ? `<span class="k"> · played: ${esc(words ? words.previousBot(prompt.played, prompt.bot_round) : prompt.played)}</span>` : "";
    return prompt.text ? `<blockquote class="rs-prompt">${esc(prompt.text)}</blockquote><p class="k rs-by">${who}${played}</p>`
      : `<p class="k">No prompt for this round${played}.</p>`;
  }

  function botBlock(bot) {
    if (!bot || !(bot.files || []).length) return "";
    const names = bot.files.map((f) => `${esc(f.path)} <span class="k">${num(f.bytes)} bytes</span>`).join(", ");
    return `<div class="rs-bot"><h5>Bot code${bot.uploaded_by ? ` <span class="k">sent by ${esc(bot.uploaded_by)}</span>` : ""}</h5>` +
      `<details class="rs-file" data-bot="${esc(bot.code_api || "")}"><summary>Show the code: ${names}</summary><div class="rs-code"><p class="k">Loading…</p></div></details></div>`;
  }

  // A bot's source is fetched only when someone unfolds it (a round's payload stays small).
  function wireBots(box) {
    box.querySelectorAll("details[data-bot]").forEach((details) => {
      details.addEventListener("toggle", async () => {
        if (!details.open || details.dataset.loaded || !details.dataset.bot) return;
        details.dataset.loaded = "1";
        const code = details.querySelector(".rs-code");
        try {
          const bot = await getJson(details.dataset.bot);
          code.innerHTML = (bot.files || []).map((f) => `<p class="k rs-path">${esc(f.path)}</p>` +
            (f.text != null ? `<pre><code>${esc(f.text)}</code></pre>` : `<p class="k">${esc(f.note || "not shown")}</p>`)).join("");
        } catch (error) {
          delete details.dataset.loaded;
          code.innerHTML = `<p class="bad-note">Could not load the code: ${esc(error.message)}.</p>`;
        }
      });
    });
  }

  function roundBody(data) {
    const teams = data.teams || [];
    const links = [data.links && data.links.page ? `<a class="btn" href="${esc(data.links.page)}">Round page: map and timeline →</a>` : "",
      data.links && data.links.replay ? `<a class="btn ghost" href="${esc(data.links.replay)}" download>Download the replay</a>` : ""].join("");
    const table = `<div class="rs-table" role="table" aria-label="Round ${data.round} results"><div class="rs-row rs-head" aria-hidden="true">` +
      `<span>Place</span><span>Team</span><span class="n">Pts</span><span class="n">Infantry</span><span class="n">Civilians</span><span class="n">Civic c.</span></div>` +
      teams.map((t) => `<div class="rs-row${t.round_won ? " won" : ""}" role="row" style="--c:${esc(t.color || "#888")}">` +
        `<span role="cell">${ordinal(t.placement)}</span><span role="cell" class="rs-name">${esc(t.name)}</span>` +
        `<span class="n" role="cell">${num(t.points)}</span><span class="n" role="cell">${num(t.infantry_killed)}</span>` +
        `<span class="n" role="cell">${num(t.civilians_killed)}</span><span class="n" role="cell">${num(t.civic_centres_destroyed)}</span></div>`).join("") + `</div>`;
    const each = teams.map((t) => `<details class="rs-team" style="--c:${esc(t.color || "#888")}">` +
      `<summary><span class="rs-place">${ordinal(t.placement)}</span><b>${esc(t.name)}</b>` +
      `<span class="k rs-sum">${t.prompt && t.prompt.text ? "prompt, " : ""}stats${t.bot && t.bot.files && t.bot.files.length ? ", bot code" : ""}</span></summary>` +
      `<div class="rs-team-body"><h5>Prompt</h5>${promptBlock(t.prompt)}<h5>Stats</h5>${statGroups(t.groups || [])}` +
      (t.rejects ? `<p class="k">${num(t.rejects)} order${t.rejects === 1 ? "" : "s"} rejected.</p>` : "") +
      `${botBlock(t.bot)}<p><a href="${esc(t.team_href)}">${esc(t.name)}'s team page →</a></p></div></details>`).join("");
    return `<div class="rs-links">${links}</div>${table}<h4 class="rs-h">Each team: prompt, stats, bot</h4>${each}` +
      (data.bots_note ? `<p class="k">${esc(data.bots_note)}</p>` : "");
  }

  function wireRounds(box, id) {
    box.querySelectorAll("details.rd").forEach((details) => {
      details.addEventListener("toggle", async () => {
        if (!details.open || details.dataset.loaded) return;
        details.dataset.loaded = "1";
        const body = details.querySelector(".rd-body");
        try {
          body.innerHTML = roundBody(await getJson(`/api/tournaments/${encodeURIComponent(id)}/rounds/${details.dataset.round}`));
          wireBots(body);
        } catch (error) {
          delete details.dataset.loaded;
          body.innerHTML = `<p class="bad-note">Could not load round ${details.dataset.round}: ${esc(error.message)}. Close and open it to try again.</p>`;
        }
      });
    });
    const wanted = /^#round-(\d+)$/.exec(location.hash);
    const target = wanted && box.querySelector(`#round-${wanted[1]}`);
    if (target) { target.open = true; target.scrollIntoView({ block: "start" }); }
  }

  function teamCards(teams) {
    return `<div class="tm-cards">` + teams.map((t) => `<a class="tm-card" href="${esc(t.href)}" style="--c:${esc(t.color || "#888")}">` +
      `<b>${esc(t.name)}</b><span class="k">${t.members && t.members.length ? esc(t.members.join(", ")) : "No one joined"}</span></a>`).join("") + `</div>`;
  }

  function remembered() {
    try { return JSON.parse(localStorage.getItem("arena_me") || "null"); } catch (_) { return null; }
  }

  /** The hero's call to action: pick a team in the sidebar while the tournament can still be joined. */
  function joinButton(data) {
    const s = data.summary || {};
    const me = remembered();
    if (s.state === "finished" || (me && me.tournament_id === data.id && me.team)) return "";
    return `<a class="btn acc t-cta t-join-cta" data-player-only href="#sb-teams">Join a team</a>`;
  }

  function hero(data, isFront) {
    const s = data.summary || {};
    const rounds = roundsWords(s);
    const lead = s.leader_name ? ` · ${swatch(s.leader_color)}<b>${esc(s.leader_name)}</b> ${s.state === "finished" ? "won" : "leads"}` : "";
    const live = s.state === "live" ? ` <a class="btn" href="/live">Watch it live →</a>` : "";
    const crumb = isFront ? `<p class="crumb"><a href="/tournaments">All tournaments</a> ›</p>` : `<p class="crumb"><a href="/tournaments">Tournaments</a> ›</p>`;
    return `<div class="t-hero-row"><div>${crumb}<h1 class="t-title">${esc(s.name || "Tournament")}</h1>` +
      `<p class="t-sub">${badge(s.state || "finished")}<span>${esc(when(s.started_at))}</span><span>${esc(rounds)}${lead}</span>${live}</p></div>` +
      `<div class="t-ctas" data-player-only><a class="k t-how" href="/about">How it works</a>${joinButton(data)}</div></div>`;
  }

  /** Setup: "Waiting for players — N joined" and the live list of joins (newest first). */
  function waitingBlock(teamsData) {
    const joins = (teamsData && teamsData.joins) || [];
    const count = (teamsData && (teamsData.teams || []).reduce((sum, t) => sum + (t.members || []).length, 0)) || joins.length;
    const colors = {};
    ((teamsData && teamsData.teams) || []).forEach((t) => { colors[t.slug] = t.color; });
    const items = joins.map((j) => `<li>${swatch(colors[j.team])}<b>${esc(j.name)}</b> joined ${esc(j.team_name || j.team)}` +
      `<span class="k"> · ${esc(new Date(j.joined_at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }))}</span></li>`).join("");
    return `<h2 id="h-wait">Players · ${count} joined</h2>` +
      (items ? `<ul class="t-joins">${items}</ul>` : `<p class="k">Nobody yet. Pick a team${document.getElementById("t-side") ? " in Teams" : ""} to be the first.</p>`);
  }

  function render(main, data, isFront) {
    const played = (data.rounds || []).length > 0;
    const charts = data.charts || { rounds: [], metrics: [], teams: [] };
    const side = document.getElementById("t-side");
    const head = document.getElementById("t-head");
    const heroHtml = `<section class="t-hero">${hero(data, isFront)}</section>`;
    if (head) head.innerHTML = heroHtml;
    const state = (data.summary && data.summary.state) || "";
    main.innerHTML = (head ? "" : heroHtml) +
      (state === "setup" ? `<section class="t-sec t-wait" aria-labelledby="h-wait" aria-live="polite">${waitingBlock(lastTeams)}</section>` : "") +
      (!side ? `<section class="t-sec" aria-labelledby="h-lb"><h2 id="h-lb">Leaderboard</h2>${leaderboard(data.leaderboard || [], played)}</section>` : "") +
      (charts.rounds.length ? `<section class="t-sec t-charts" aria-labelledby="h-ch"><h2 id="h-ch">Across the rounds</h2><p class="k tc-note">Running totals after each round (bottom axis: round). Tap a team to pick it out.</p>${legend(charts.teams)}` +
        `<div class="tc-grid4">${charts.metrics.map((m) => `<div class="tc-host" data-metric="${esc(m.id)}" data-label="${esc(m.label)}"></div>`).join("")}</div></section>` : "") +
      (played ? `<section class="t-sec" aria-labelledby="h-rd"><h2 id="h-rd">Rounds</h2><div class="rd-list">${data.rounds.slice().reverse().map(roundRow).join("")}</div></section>` : "") +
      (!played && state === "live" ? `<p class="k">Round 1 is playing. Its results, prompts and code show here when the match ends.</p>` : "") +
      (played ? `<p class="k t-rule">${esc(data.ranking_rule || "")}</p>` : "") +
      (!side ? `<section class="t-sec" aria-labelledby="h-tm"><h2 id="h-tm">Teams</h2>${teamCards(data.teams || [])}</section>` : "");
    const drawAll = () => main.querySelectorAll(".tc-host").forEach((host) => root.ArenaChart.draw(host, charts.rounds, charts.teams, host.dataset.metric, host.dataset.label));
    drawAll();
    // Redraw when a chart's width changes enough (rotating a phone, resizing the projector window).
    let resizeTimer = 0;
    root.onresize = () => {
      clearTimeout(resizeTimer);
      resizeTimer = setTimeout(() => {
        const host = main.querySelector(".tc-host");
        if (host && Math.abs((host.clientWidth - 24) - Number(host.dataset.width || 0)) > 40) {
          drawAll();
          const pinned = main.querySelector(".tc-legend button[aria-pressed='true']");
          if (pinned) main.querySelectorAll(".tc-line").forEach((line) => line.classList.toggle("on", line.dataset.slot === pinned.dataset.slot));
        }
      }, 200);
    };
    const chartSection = main.querySelector(".t-charts");
    if (chartSection) wireLegend(chartSection);
    wireRounds(main, data.id);
    announce({ page: "tournament", id: data.id, summary: data.summary || {} });
    document.title = isFront ? "Leaderboard · Arena" : `${(data.summary && data.summary.name) || "Tournament"} · Arena`;
  }

  let lastTeams = null;

  /** The shared sidebar (tsidebar.js) for this tournament; its teams feed the Setup list of joins. */
  function mountSidebar(id) {
    const side = document.getElementById("t-side");
    if (!side || !root.ArenaSidebar) { if (side) side.remove(); return; }
    side.hidden = false;
    root.ArenaSidebar.mount(side, { tournamentId: id, team: null, onTeams(data) {
      lastTeams = data;
      const wait = document.querySelector(".t-wait");
      if (wait) wait.innerHTML = waitingBlock(data);
    } });
  }

  /** What a full repaint would lose: the open rounds (and the loaded ones) and the scroll position. */
  function keepView(main) {
    return { open: [...main.querySelectorAll("details.rd[open]")].map((d) => d.dataset.round), y: root.scrollY };
  }

  function restoreView(main, kept) {
    kept.open.forEach((round) => { const d = main.querySelector(`details.rd[data-round="${CSS.escape(round)}"]`); if (d) d.open = true; });
    root.scrollTo(0, kept.y);
  }

  async function tournamentPage(main, id, isFront) {
    const adminSlot = document.getElementById("t-admin");
    if (adminSlot) adminSlot.dataset.tournament = id;
    mountSidebar(id);
    let shownBody = "", shownHead = "", loaded = false;
    const refresh = async () => {
      try {
        const { data } = await liveJson(`/api/tournaments/${encodeURIComponent(id)}`);
        const state = (data.summary && data.summary.state) || "";
        // A round landing (revealed_through moved), the state or the leaderboard changing repaints the body,
        // keeping open rounds and the scroll; a summary-only change (name, leader) repaints only the header.
        const bodyKey = JSON.stringify([state, data.rounds, data.leaderboard, data.charts && data.charts.rounds]);
        const headKey = JSON.stringify(data.summary);
        if (bodyKey !== shownBody) {
          const kept = loaded ? keepView(main) : null;
          shownBody = bodyKey; shownHead = headKey;
          render(main, data, isFront);
          if (kept) restoreView(main, kept);
        } else if (headKey !== shownHead) {
          shownHead = headKey;
          const head = document.getElementById("t-head");
          if (head) head.innerHTML = `<section class="t-hero">${hero(data, isFront)}</section>`;
          document.title = isFront ? "Leaderboard · Arena" : `${(data.summary && data.summary.name) || "Tournament"} · Arena`;
        }
        loaded = true;
        return state;
      } catch (error) {
        const side = document.getElementById("t-side");
        if (!loaded && side) side.hidden = true;  // nothing to list for a tournament that does not load
        if (!loaded) main.innerHTML = isFront ? frontEmpty(`The leaderboard could not load (${esc(error.message)}).`)
          : `<p class="crumb"><a href="/tournaments">Tournaments</a> ›</p><p class="bad-note">Could not load this tournament: ${esc(error.message)}. <a href="">Try again</a>.</p>`;
        return "";
      }
    };
    const state = await refresh();
    const live = poll(async () => { live.setEvery((await refresh()) === "finished" ? 30000 : 5000); }, state === "finished" ? 30000 : 5000);
  }

  // ---- /tournaments/<id>/team/<slug>: the participant's page --------------------------------------

  const sentHere = (team) => { try { return JSON.parse(localStorage.getItem("arena_prompts_" + team) || "{}"); } catch (_) { return {}; } };
  const STATUS = { queued: "queued", writing: "writing", checking: "testing", ready: "built", failed: "failed", waiting: "waiting" };

  function submissionItem(sub, mine) {
    const text = sub.text != null ? sub.text : mine[sub.id];
    const g = sub.generation || {};
    const built = g.status ? `<span class="tv-status ${esc(g.status)}">${esc(STATUS[g.status] || g.status)}</span>` : "";
    const why = g.status === "failed" && g.reason ? `<p class="k tv-why">${esc(g.reason)}</p>` : "";
    const body = text != null ? `<blockquote class="rs-prompt">${esc(text)}</blockquote>` + (sub.text == null ? `<p class="k">Only this browser shows it until the match ends.</p>` : "")
      : `<p class="k">${esc(sub.hidden || "Hidden until the match ends.")}</p>`;
    const code = sub.code_api ? `<details class="rs-file" data-code="${esc(sub.code_api)}"><summary>The code it became</summary><pre><code>Loading…</code></pre></details>` : "";
    return `<li class="tv-sub${sub.played ? " played" : ""}"><div class="tv-sub-head"><b>${esc(sub.name || "Someone")}</b>` +
      `<span class="k">${esc(when(sub.sent))}</span>${sub.played ? `<span class="tv-played">played</span>` : ""}${built}</div>${body}${why}${code}</li>`;
  }

  /** A round the team sent nothing for: which bot played (or plays). Never 'starter' once the team has its own bot. */
  function noPromptWords(r) {
    const verb = r.result ? "played" : "plays";
    if (Number(r.played_bot_round) && Number(r.played_bot_round) !== Number(r.round)) {
      return r.result && root.ArenaPromptWords ? root.ArenaPromptWords.noNewPromptWords(r.played_bot_round) : `No new prompt: the round ${r.played_bot_round} bot ${verb} again.`;
    }
    if (r.played_source === "starter") return `No prompt: the starter bot ${verb}.`;
    if (r.played_source === "bot") return `No new prompt: the team's last bot ${verb}.`;
    return "No prompt for this round yet.";
  }

  function teamRounds(data, team) {
    const mine = sentHere(team);
    if (!(data.rounds || []).length) return `<p class="k">No prompt yet. Send one above: it plays in the next round.</p>`;
    return data.rounds.map((r) => {
      const res = r.result;
      const how = res ? `${ordinal(res.placement)} of ${res.teams} · ${num(res.points)} pts · infantry ${num(res.infantry_killed)} · civilians ${num(res.civilians_killed)} · civic centres ${num(res.civic_centres_destroyed)}` : "Not played yet";
      const link = res && res.round_page ? ` <a href="${esc(res.round_page)}">Round page →</a>` : "";
      const subs = r.submissions.length ? `<ol class="tv-subs">${r.submissions.map((sub) => submissionItem(sub, mine)).join("")}</ol>`
        : `<p class="k">${esc(noPromptWords(r))}</p>`;
      return `<div class="tv-round${res && res.result === "win" ? " won" : ""}"><h3>Round ${r.round} <span class="k">${esc(how)}</span>${link}</h3>${subs}</div>`;
    }).join("");
  }

  function wireCode(box) {
    box.querySelectorAll("details[data-code]").forEach((details) => {
      details.addEventListener("toggle", async () => {
        if (!details.open || details.dataset.loaded) return;
        details.dataset.loaded = "1";
        const response = await fetch(details.dataset.code).catch(() => null);
        details.querySelector("code").textContent = response && response.ok ? await response.text() : "Could not load the code.";
      });
    });
  }

  function teamHero(data, team) {
    const s = data.summary || {};
    const t = (data.teams || []).find((x) => x.slot === team) || { name: team.charAt(0).toUpperCase() + team.slice(1), members: [] };
    const row = (data.leaderboard || []).find((x) => x.slot === team);
    const standing = row && (data.rounds || []).length ? `<span><b>${ordinal(row.rank)}</b> · ${num(row.rounds_won)} rounds won · ${num(row.points)} pts</span>` : "";
    const links = [t.slack_url ? `<a href="${esc(t.slack_url)}" target="_blank" rel="noopener">Slack ${esc(t.slack_channel || "")}</a>` : "",
      t.linear_url ? `<a href="${esc(t.linear_url)}" target="_blank" rel="noopener">Linear ${esc(t.linear_project || "")}</a>` : "",
      s.state === "live" ? `<a href="/live">Live map →</a>` : ""].filter(Boolean).join("");
    return `<p class="crumb"><a href="/tournaments/${encodeURIComponent(data.id)}">${esc(s.name || "Tournament")}</a> ›</p>` +
      `<h1 class="t-title tv-title" style="--c:${esc(t.color || "#888")}">${esc(t.name)}</h1>` +
      `<p class="t-sub">${badge(s.state || "finished")}${standing}<span>${t.members && t.members.length ? esc(t.members.join(", ")) : "No one has joined yet"}</span></p>` +
      (links ? `<p class="tv-links">${links}</p>` : "");
  }

  async function teamView(id, team) {
    const hero = document.getElementById("tv-hero"), rounds = document.getElementById("tv-rounds"), board = document.getElementById("tv-board");
    let shown = "";
    const refresh = async () => {
      try {
        const [data, prompts] = await Promise.all([getJson(`/api/tournaments/${encodeURIComponent(id)}`),
          getJson(`/api/tournaments/${encodeURIComponent(id)}/prompts?team=${encodeURIComponent(team)}`)]);
        const s = data.summary || {};
        const wasOpen = root.arenaPromptOpen === true;
        root.arenaPromptOpen = !!data.is_current && s.state !== "finished";
        document.getElementById("upload").hidden = !root.arenaPromptOpen;
        if (root.arenaPromptOpen && !wasOpen) root.dispatchEvent(new Event("arena-prompt-open"));
        hero.innerHTML = teamHero(data, team);
        const key = JSON.stringify(prompts) + Object.keys(sentHere(team)).length;
        if (key !== shown) {  // repaint only on change: an open code fold stays open
          shown = key;
          rounds.innerHTML = teamRounds(prompts, team);
          wireCode(rounds);
        }
        board.innerHTML = leaderboard(data.leaderboard || [], (data.rounds || []).length > 0).replace('class="lb"', 'class="lb compact"') +
          `<p class="k"><a href="/tournaments/${encodeURIComponent(id)}">The whole tournament: charts and every round →</a></p>`;
        board.querySelectorAll(".lb-row").forEach((el) => { if (el.querySelector(`a[href$="/team/${team}"]`)) el.classList.add("me"); });
        document.title = `${(data.teams || []).find((x) => x.slot === team)?.name || "My team"} · ${s.name || "Tournament"} · Arena`;
        return s.state;
      } catch (error) {
        hero.innerHTML = `<p class="bad-note">Could not load this team: ${esc(error.message)}. <a href="">Try again</a>.</p>`;
        return "";
      }
    };
    const state = await refresh();
    if (state !== "finished") setInterval(refresh, 10000);
  }

  /** The front page with nothing to show (no tournament, or the server failed): never a bare "Loading…". */
  function frontEmpty(problem) {
    return `<section class="t-hero"><div class="t-hero-row"><div><h1 class="t-title">0 A.D. Arena</h1>` +
      `<p class="t-sub">${problem ? `${problem} <a href="">Try again</a> or ` : "No tournament yet. "}join now: your team's page opens as soon as the organiser starts one.</p></div>` +
      `<div class="t-ctas"><a class="k" href="/about">How it works</a><a class="btn acc t-cta" href="/join">Join</a></div></div></section>` +
      `<p class="k"><a href="/tournaments">Every tournament →</a></p>`;
  }

  async function frontPage(main) {
    try {
      const chosen = frontTournament(await getJson("/api/tournaments"));
      if (!chosen) { const side = document.getElementById("t-side"); if (side) side.remove(); main.innerHTML = frontEmpty(""); return; }
      await tournamentPage(main, chosen.id, true);
    } catch (error) {
      const side = document.getElementById("t-side");
      if (side && side.hidden) side.remove();
      main.innerHTML = frontEmpty(`The leaderboard could not load (${esc(error.message)}).`);
    }
  }

  /** ADMIN-INPLACE.md: load the admin's in-place controls only in a browser that holds an admin key (or is
   handing one over with ?key=), so everyone else makes no extra requests. */
  function loadAdminControls() {
    let hasKey = false;
    try { hasKey = !!localStorage.getItem("arena_admin_key"); } catch (_) { /* private mode */ }
    hasKey = hasKey || /[#&]admin_key=/.test(location.hash);  // handed over from the admin host (admininplace.js)
    hasKey = hasKey || /^admin\./i.test(location.hostname);  // on admin.gameplan-science.com everyone is the admin (no key)
    if (!hasKey && !/[?&]key=/.test(location.search)) return;
    const css = document.createElement("link");
    css.rel = "stylesheet"; css.href = "/static/css/admininplace.css?v=tc1";
    document.head.appendChild(css);
    const script = document.createElement("script");
    script.src = "/static/js/admininplace.js?v=all8";
    document.body.appendChild(script);
  }

  function start() {
    loadAdminControls();
    const id = tournamentIdOf(location.pathname), team = teamOf(location.pathname);
    if (id && team) { teamView(id, team); return; }
    const main = document.getElementById("t-main");
    if (!main) return;
    if (id) tournamentPage(main, id, false);
    else if (document.getElementById("t-list")) listPage(document.getElementById("t-list"));
    else frontPage(main);
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start); else start();
})(typeof window !== "undefined" ? window : globalThis);
