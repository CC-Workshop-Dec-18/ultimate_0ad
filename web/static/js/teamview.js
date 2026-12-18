/* The team page /tournaments/<id>/team/<slug> (FLOW-2): first the team strategy box for the round it will play
   (your name, prefilled from /join: only people on the team may send its prompt; one text box, Send), then one row per planned round
   with two tabs, "Prompt" and "Round stats". The left sidebar (teams, join, leaderboard) is the tournament
   lane's ArenaSidebar (tsidebar.js); without it a small leaderboard stands in. Pure helpers are exported for node tests. */
(function (root) {
  /** {tournamentId, team} from /tournaments/<id>/team/<slug>, or null. Pure. */
  function pageOf(pathname) {
    const parts = String(pathname || "").split("/").filter(Boolean);
    return parts[0] === "tournaments" && parts[1] && parts[2] === "team" && parts[3]
      ? { tournamentId: decodeURIComponent(parts[1]), team: decodeURIComponent(parts[3]) } : null;
  }

  /** Who sends: the name /join handed over (#name=), else the name /join saved for this tournament, else the last
      name used in this browser, else "". Pure. */
  function senderName(me, lastName, tournamentId, hashName) {
    if (hashName) return String(hashName);
    if (me && me.name && (!me.tournament_id || me.tournament_id === tournamentId)) return String(me.name);
    return String(lastName || "");
  }

  /** Every planned round (and any played past the plan), oldest first, with the team's prompts and result. Pure. */
  function roundRows(planned, teamRounds) {
    const byRound = new Map((teamRounds || []).map((r) => [Number(r.round), r]));
    const last = Math.max(Number(planned) || 0, ...[...byRound.keys()].filter(isFinite), 0);
    const rows = [];
    for (let n = 1; n <= last; n += 1) {
      const r = byRound.get(n) || {};
      rows.push({ round: n, result: r.result || null, isRevealed: !!r.is_revealed, submissions: r.submissions || [],
        playedSource: r.played_source || null, botRound: Number(r.played_bot_round) || 0 });
    }
    return rows;
  }

  /** The strategy box's round and the words under its title. Pure. */
  function strategyWords(status) {
    const d = status || {};
    const next = Number(d.next_prompt_round) || 0;
    if (!next) return { round: 0, when: "" };
    if (d.rounds_total && next > Number(d.rounds_total)) return { round: 0, when: `The tournament ends after round ${d.rounds_total}: nothing sent now would play.` };
    if (d.stage === "match") return { round: next, when: `The match is on. What you send now plays in round ${next}.` };
    if (d.stage === "review") return { round: next, when: `Review time. What you send now plays in round ${next}.` };
    return { round: next, when: next === 1 ? "Before the first match: what you send now plays in round 1." : `What you send now plays in round ${next}.` };
  }

  const STEP = { queued: "queued", writing: "agent writing", checking: "testing", ready: "ready", failed: "failed" };

  /** A submission's status in words. Pure. */
  function statusWords(submission) {
    const g = submission.generation || {};
    const step = STEP[g.status] || "waiting for the agent";
    return submission.played ? `${step} · this one played` : step;
  }

  /** The bot the team plays without a new prompt: the one pinned in its newest round. {round: the round whose prompt
      made it (0: unknown, e.g. an organiser upload), ownBot: false while only the starter has played}. Pure. */
  function lastBot(teamRounds) {
    const pinned = (teamRounds || []).filter((r) => r.played_source).sort((a, b) => b.round - a.round)[0];
    if (!pinned || pinned.played_source !== "bot") {
      const earlier = (teamRounds || []).filter((r) => r.played_source === "bot").sort((a, b) => b.round - a.round)[0];
      return earlier ? { round: Number(earlier.played_bot_round) || 0, ownBot: true } : { round: 0, ownBot: false };
    }
    return { round: Number(pinned.played_bot_round) || 0, ownBot: true };
  }

  /** 'Your round 1 bot plays again', 'Your last bot plays again' or 'The starter bot plays'. Pure. */
  function fallbackWords(bot) {
    if (!bot || !bot.ownBot) return "The starter bot plays";
    return bot.round ? `Your round ${bot.round} bot plays again` : "Your last bot plays again";
  }

  const SHORT = { queued: "queued", writing: "writing", checking: "testing", ready: "ready", failed: "failed" };

  /** A sent prompt's way to a bot: ['writing', 'ready']; one word per step, in order, none repeated. Pure. */
  function stepWords(prompt) {
    const out = [];
    for (const step of (prompt && prompt.steps) || []) {
      const word = SHORT[step.status];
      if (word && word !== "queued" && out[out.length - 1] !== word) out.push(word);
    }
    const now = prompt && prompt.generation && SHORT[prompt.generation.status];
    if (now && now !== "queued" && out[out.length - 1] !== now) out.push(now);
    return out.length ? out : ["waiting for the agent"];
  }

  /** What plays in the round the box is for, in one line for everyone on the team: {lead, steps, tone, note}.
      `status`: GET /api/prompts?team=; `bot`: lastBot(). `timeText` formats an ISO time. Pure. */
  function nextBotLine(status, bot, timeText) {
    const d = status || {};
    const next = Number(d.next_prompt_round) || 0;
    if (!next || (d.rounds_total && next > Number(d.rounds_total))) return null;
    const current = d.current;
    const at = (iso) => (iso ? (timeText ? timeText(iso) : iso) : "");
    if (current && Number(current.round) >= next) {
      const steps = stepWords(current);
      const failed = steps[steps.length - 1] === "failed";
      return { lead: `Round ${current.round} strategy sent at ${at(current.time)}${current.name ? " by " + current.name : ""}`, steps,
        tone: failed ? "bad" : steps[steps.length - 1] === "ready" ? "ok" : "",
        note: failed ? `The agent could not build it. ${fallbackWords(bot)} unless you send a new one.` : "" };
    }
    // Sent before the cutoff for the match about to play: that bot plays this round and the next too, unless replaced.
    const carried = current ? { round: Number(current.round), ownBot: true } : bot;
    const plays = fallbackWords(carried);
    const own = !!(carried && carried.ownBot);
    return { lead: `Round ${next}: ${own ? "no new strategy yet" : "no strategy yet"}. ${plays} unless you send ${own ? "a new one" : "one"}.`,
      steps: [], tone: "", note: "" };
  }

  /** The prompt 'Reuse round N prompt' fills the box with: the one behind the bot that plays next, if its text is
      known here (public once its match ended, or sent from this browser). {round, text} or null. Pure. */
  function reusablePrompt(teamRounds, bot, sentHere) {
    if (!bot || !bot.round) return null;
    const row = (teamRounds || []).find((r) => Number(r.round) === bot.round);
    const subs = (row && row.submissions) || [];
    const pick = subs.find((x) => x.played) || subs.find((x) => x.generation && x.generation.status === "ready") || null;
    const text = pick ? (pick.text != null ? pick.text : (sentHere || {})[pick.id]) : null;
    return text ? { round: bot.round, text: String(text) } : null;
  }

  /** The team's members for the hero: the live join list (GET /api/tournaments/<id>/teams) when it answered,
      else the tournament summary's. Pure. */
  function heroMembers(summaryTeam, liveTeams, slug) {
    const live = (liveTeams || []).find((x) => x.slug === slug || x.slot === slug);
    const members = live ? live.members : summaryTeam && summaryTeam.members;
    return (members || []).map((m) => (typeof m === "string" ? m : m && m.name)).filter(Boolean);
  }

  /** The newest prompt of a played round that did not play, as {status, ready_at, reason}, or null. Pure. */
  function unplayedPrompt(row) {
    if (!row || !(row.result || row.playedSource) || !row.submissions.length || row.submissions.some((x) => x.played)) return null;
    if (row.botRound === row.round) return null;  // a prompt of this round played (the flag is missing on old rows)
    const newest = row.submissions[0], g = newest.generation || {};
    return { status: g.status || "waiting", ready_at: g.status === "ready" ? g.time : null, reason: g.status === "failed" ? g.reason : null };
  }

  const api = { unplayedPrompt, heroMembers, pageOf, senderName, roundRows, strategyWords, statusWords, lastBot, fallbackWords, stepWords, nextBotLine, reusablePrompt };
  if (typeof module === "object" && module.exports) { module.exports = api; return; }
  if (typeof document === "undefined") return;

  // ---- in the browser ---------------------------------------------------------------------------
  const here = pageOf(location.pathname);
  if (!here) return;
  const { tournamentId, team } = here;
  const enc = encodeURIComponent;
  const el = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const when = (iso) => {
    const t = Date.parse(iso || "");
    return isFinite(t) ? new Date(t).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) : "";
  };
  const ordinal = (n) => { const v = Number(n), t = v % 100, u = v % 10; return v + (t >= 11 && t <= 13 ? "th" : u === 1 ? "st" : u === 2 ? "nd" : u === 3 ? "rd" : "th"); };
  const stored = (key, fallback) => { try { return JSON.parse(localStorage.getItem(key) || "null") || fallback; } catch (_) { return fallback; } };
  const sentKey = `arena_sent_${tournamentId}_${team}`;  // this browser's own texts, shown before the reveal

  async function getJson(url) {
    // livepoll.js: ETag + If-None-Match, so polling unchanged data costs a 304.
    if (root.ArenaLive) return (await root.ArenaLive.getJson(url)).data;
    const response = await fetch(url, { cache: "no-store" });
    if (!response.ok) throw new Error(`${response.status}`);
    return response.json();
  }

  el("tv-back").href = `/tournaments/${enc(tournamentId)}`;
  const joined = stored("arena_me", {});
  if (el("tv-joined-as") && joined && joined.name && joined.team === team && (!joined.tournament_id || joined.tournament_id === tournamentId)) {
    el("tv-joined-as").textContent = `You joined as ${joined.name}.`;  // this browser joined this team
    el("tv-joined-as").hidden = false;
  }

  let sidebar = null;
  if (root.ArenaSidebar && typeof root.ArenaSidebar.mount === "function") {
    try { sidebar = root.ArenaSidebar.mount(el("t-side"), { tournamentId, team }); } catch (_) { sidebar = null; }
  }

  // Stand-in leaderboard when the shared sidebar is not there.
  function fallbackBoard(data) {
    if (sidebar) return;
    const rows = data.leaderboard || [];
    el("t-side").innerHTML = rows.length ? `<h2 class="tv-side-h">Leaderboard</h2><ol class="tv-board">` + rows.map((r) =>
      `<li class="${r.slot === team ? "me" : ""}"><span>${esc(r.rank)}</span><a href="${esc(r.team_href || "#")}"><i class="sw" style="background:${esc(r.color || "#888")}"></i>${esc(r.name)}</a>` +
      `<span>${esc(r.rounds_won || 0)} won</span><span>${esc(r.points || 0)} pts</span></li>`).join("") + "</ol>" : "";
  }

  function hero(data, liveTeams) {
    const s = data.summary || {};
    const t = (data.teams || []).find((x) => x.slot === team) || { name: team.charAt(0).toUpperCase() + team.slice(1), members: [] };
    el("tv-back").textContent = `← ${s.name || "Tournament"}`;
    const links = [t.slack_url ? `<a href="${esc(t.slack_url)}" target="_blank" rel="noopener">Slack ${esc(t.slack_channel || "")}</a>` : "",
      t.linear_url ? `<a href="${esc(t.linear_url)}" target="_blank" rel="noopener" title="3 issues, one per role; each round you add a sub-issue to yours">Linear ${esc(t.linear_project || "")}</a>` : ""].filter(Boolean).join("");  // the live map, stage and countdown live in the sidebar
    const stage = s.state === "setup" ? "Waiting to start" : s.state === "live" ? (s.current_round ? `Round ${s.current_round} of ${s.rounds_planned || "?"}` : "Live") : "Finished";
    const members = heroMembers(t, liveTeams, team);
    document.title = `${t.name} · ${s.name || "Tournament"} · Arena`;
    return `<h1 class="t-title tv-title" style="--c:${esc(t.color || "#888")}">${esc(t.name)}</h1>` +
      `<p class="t-sub"><span>${esc(stage)}</span><span>${members.length ? esc(members.join(", ")) : "No one has joined yet"}</span></p>` +
      (links ? `<p class="tv-links">${links}</p>` : "");
  }

  // ---- the strategy box ----
  let status = null;
  function showStrategy(open, words) {
    el("strategy").hidden = !open || !words.round;
    el("strategy-closed").hidden = open && !!words.round;
    el("strategy-closed").textContent = !open ? "This tournament is not taking strategies now." : words.when;
    if (open && words.round) {
      el("strategy-round").textContent = `Round ${words.round}`;
      el("strategy-when").textContent = words.when;
    }
  }

  let shownNext = "", reuse = null;
  function showNextBot(line, reusable) {
    const html = !line ? "" : `${esc(line.lead)}` +
      (line.steps.length ? ` <span class="tv-step">→ ${line.steps.map((w) => w === "ready" || w === "failed" ? `<b class="${w === "ready" ? "ok" : "bad"}">${esc(w)}</b>` : esc(w)).join(" → ")}</span>` : "") +
      (line.note ? `<br><span class="tv-step">${esc(line.note)}</span>` : "");
    if (html !== shownNext) { shownNext = html; el("strategy-next").innerHTML = html; }
    reuse = reusable;
    const button = el("strategy-reuse");
    button.hidden = !reusable;
    if (reusable) button.textContent = `Reuse round ${reusable.round} prompt`;
  }
  el("strategy-reuse").addEventListener("click", () => {
    if (!reuse) return;
    const box = el("strategy-text");
    box.value = reuse.text;
    box.focus();
    box.setSelectionRange(box.value.length, box.value.length);
    el("strategy-verdict").className = "up-verdict";
    el("strategy-verdict").textContent = `Round ${reuse.round}'s prompt is in the box: edit it, then Send.`;
  });

  async function send() {
    const text = el("strategy-text").value;
    const verdict = el("strategy-verdict");
    if (!text.trim()) { verdict.className = "up-verdict bad"; verdict.textContent = "Write your team's strategy first."; return; }
    const name = el("strategy-name").value.trim().replace(/\s+/g, " ");
    if (!name) { verdict.className = "up-verdict bad"; verdict.textContent = "Type your name first: the one you joined this team with."; el("strategy-name").focus(); return; }
    try { localStorage.setItem("arena_name", name); } catch (_) { /* private mode */ }
    el("strategy-send").disabled = true;
    verdict.className = "up-verdict"; verdict.textContent = "Sending…";
    try {
      const response = await fetch("/api/prompt", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ team, tournament: tournamentId, prompt: text, name }) });
      const body = await response.json().catch(() => ({}));
      if (response.ok && body.status === "accepted") {
        const mine = stored(sentKey, {});
        mine[body.id] = text;
        try { localStorage.setItem(sentKey, JSON.stringify(mine)); } catch (_) { /* private mode */ }
        verdict.className = "up-verdict ok";
        verdict.textContent = `Sent at ${when(body.time)}: it plays in round ${body.round}. Send again to replace it.`;
        refresh();
      } else {
        verdict.className = "up-verdict bad";
        verdict.textContent = (body.errors && body.errors.join(" ")) || body.error || `Not sent (${response.status}). Try again.`;
        if (body.code === "not_on_team") {  // the name is not on this team: one tap to join it
          verdict.textContent = verdict.textContent.replace(/\s*Join \S+ first: \S+$/, " ");
          const link = document.createElement("a");
          link.href = "/join?team=" + encodeURIComponent(team);
          link.textContent = "Join this team first →";
          verdict.appendChild(link);
        }
      }
    } catch (_) {
      verdict.className = "up-verdict bad"; verdict.textContent = "Not sent: the connection failed. Try again.";
    } finally {
      el("strategy-send").disabled = false;
    }
  }
  el("strategy-send").addEventListener("click", send);
  (function prefillName() {
    let hashName = "";
    try { hashName = decodeURIComponent((location.hash.match(/[#&]name=([^&]*)/) || [])[1] || ""); } catch (_) { /* a bad hash */ }
    el("strategy-name").value = senderName(stored("arena_me", {}), localStorage.getItem("arena_name"), tournamentId, hashName);
    el("strategy-join").href = "/join?team=" + encodeURIComponent(team);
  })();

  // ---- rounds: one row each, tabs Prompt / Round stats ----
  const openRounds = new Set();
  const tabOf = new Map();  // round -> "prompt" | "stats"
  const statsCache = new Map();

  let nextRound = 0, bot = { round: 0, ownBot: false };
  function promptTab(row) {
    if (!row.submissions.length) return `<p class="k">${esc(noPromptWords(row))}</p>`;
    const mine = stored(sentKey, {});
    return `<ul class="tv-subs">` + row.submissions.map((s) => {
      const text = s.text != null ? s.text : mine[s.id];
      const body = text != null ? `<blockquote>${esc(text)}</blockquote>` : `<p class="k">The text shows to everyone when match ${esc(row.round)} ends.</p>`;
      const reason = s.generation && s.generation.status === "failed" && s.generation.reason ? `<p class="k bad-note">${esc(s.generation.reason)} The last good bot plays.</p>` : "";
      return `<li><p class="tv-sub-head"><b>${esc(s.name || "Your team")}</b> · ${esc(when(s.sent))} · <span class="tag">${esc(statusWords(s))}</span></p>${body}${reason}</li>`;
    }).join("") + "</ul>" + lateNote(row);
  }

  /** A played round whose prompts all missed it (the bot was ready only after the start, or failed): why. */
  function lateNote(row) {
    const words = root.ArenaPromptWords;
    const unplayed = unplayedPrompt(row);
    if (!words || !unplayed) return "";
    const previous = words.previousBot(row.playedSource, row.botRound && row.botRound !== row.round ? row.botRound : 0);
    return `<p class="k tv-late">${esc(words.notPlayedWords(unplayed, previous, when))}</p>`;
  }

  /** A round with nothing sent, in words: which bot played, or plays. */
  function noPromptWords(row) {
    if (row.result || row.playedSource) {
      const verb = row.result ? "played" : "plays";
      if (row.botRound && row.botRound !== row.round) {
        return row.result && root.ArenaPromptWords ? root.ArenaPromptWords.noNewPromptWords(row.botRound) : `No new strategy: the round ${row.botRound} bot ${verb} again.`;
      }
      if (row.playedSource === "starter") return `No strategy: the starter bot ${verb}.`;
      return `No new strategy: the team's last bot ${verb}.`;
    }
    if (row.round === nextRound) return `Nothing sent yet. ${fallbackWords(bot)} unless you send ${bot.ownBot ? "a new one" : "one"} above.`;
    return "Nothing sent for this round yet.";
  }

  function tagline(row) {
    const r = row.result;
    if (r) return `${ordinal(r.placement)} · ${r.points} pts`;
    if (row.submissions.length) return `strategy sent · ${statusWords(row.submissions[0]).replace(" · this one played", "")}`;
    if (row.playedSource) return row.botRound && row.botRound !== row.round ? `round ${row.botRound} bot playing` : "playing";
    if (row.round === nextRound && bot.ownBot) return bot.round ? `round ${bot.round} bot plays again` : "last bot plays again";
    return "not played yet";
  }

  function statsTab(row) {
    if (!row.result) return `<p class="k">Not played yet.</p>`;
    const r = row.result;
    const head = `<p><b>${esc(ordinal(r.placement))} of ${esc(r.teams)}</b> · ${esc(r.points)} pts · infantry kills ${esc(r.infantry_killed)} · civilian kills ${esc(r.civilians_killed)} · civic centres ${esc(r.civic_centres_destroyed)}</p>`;
    const full = statsCache.get(row.round);
    const groups = full ? (full.groups || []).map((g) => `<h4>${esc(g.title)}</h4><dl class="tv-stats">` +
      (g.stats || []).map((x) => `<div><dt>${esc(x.label)}</dt><dd>${esc(x.value == null ? "—" : Number(x.value).toLocaleString())}</dd></div>`).join("") + "</dl>").join("") : "";
    return head + groups + (r.round_page ? `<p><a href="${esc(r.round_page)}">Round page: every team's code and the replay →</a></p>` : "");
  }

  async function loadStats(round) {
    if (statsCache.has(round)) return;
    try {
      const data = await getJson(`/api/tournaments/${enc(tournamentId)}/rounds/${round}`);
      statsCache.set(round, (data.teams || []).find((t) => t.slot === team) || {});
      paintRounds();
    } catch (_) { /* the summary line stays */ }
  }

  let rows = [];
  function paintRounds() {
    const box = el("tv-rounds");
    if (!rows.length) { box.innerHTML = `<p class="k">No rounds planned yet.</p>`; return; }
    box.innerHTML = rows.map((row) => {
      const tab = tabOf.get(row.round) || "prompt";
      return `<details class="tv-round" data-round="${row.round}"${openRounds.has(row.round) ? " open" : ""}>` +
        `<summary><span>Round ${row.round}</span><span class="k">${esc(tagline(row))}</span></summary>` +
        `<div class="tv-tabs" role="tablist"><button type="button" role="tab" data-tab="prompt" aria-selected="${tab === "prompt"}">Prompt</button>` +
        `<button type="button" role="tab" data-tab="stats" aria-selected="${tab === "stats"}">Round stats</button></div>` +
        `<div class="tv-panel" role="tabpanel">${tab === "prompt" ? promptTab(row) : statsTab(row)}</div></details>`;
    }).join("");
    box.querySelectorAll("details.tv-round").forEach((d) => {
      const round = Number(d.dataset.round);
      d.addEventListener("toggle", () => { if (d.open) openRounds.add(round); else openRounds.delete(round); });
      d.querySelectorAll("[data-tab]").forEach((b) => b.addEventListener("click", () => {
        tabOf.set(round, b.dataset.tab);
        if (b.dataset.tab === "stats") loadStats(round);
        paintRounds();
      }));
    });
  }

  let shown = "", shownHero = "";
  async function refresh() {
    try {
      const [data, prompts, live] = await Promise.all([getJson(`/api/tournaments/${enc(tournamentId)}`),
        getJson(`/api/tournaments/${enc(tournamentId)}/prompts?team=${enc(team)}`),
        getJson(`/api/tournaments/${enc(tournamentId)}/teams`).catch(() => null)]);  // live members, like the sidebar
      const s = data.summary || {};
      const heroHtml = hero(data, live && live.teams);
      if (heroHtml !== shownHero) { shownHero = heroHtml; el("tv-hero").innerHTML = heroHtml; }  // keep focus when nothing changed
      fallbackBoard(data);
      const open = !!data.is_current && s.state !== "finished";
      if (open) status = await getJson(`/api/prompts?team=${enc(team)}`).catch(() => status);
      showStrategy(open, strategyWords(status));
      bot = lastBot(prompts.rounds);
      nextRound = open && status ? Number(status.next_prompt_round) || 0 : 0;
      if (open) showNextBot(nextBotLine(status, bot, when), reusablePrompt(prompts.rounds, bot, stored(sentKey, {})));
      rows = roundRows(s.rounds_planned, prompts.rounds);
      const key = JSON.stringify([rows, nextRound, bot]);
      if (key !== shown) { shown = key; paintRounds(); }
      return s.state;
    } catch (error) {
      el("tv-hero").innerHTML = `<p class="bad-note">Could not load this team (${esc(error.message)}). <a href="">Try again</a>.</p>`;
      return "";
    }
  }

  // Live without a refresh: every 5 s while the tab is visible (30 s once finished), at once when it comes back.
  // The strategy box is never repainted, so text being typed stays.
  refresh().then((state) => {
    if (root.ArenaLive) {
      const live = root.ArenaLive.every(state === "finished" ? 30000 : 5000, async () => {
        live.setEvery((await refresh()) === "finished" ? 30000 : 5000);
      });
    } else if (state !== "finished") setInterval(() => { if (!document.hidden) refresh(); }, 5000);
  });
})(typeof window !== "undefined" ? window : globalThis);
