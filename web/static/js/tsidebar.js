/* The tournament sidebar (FLOW-2), shared by the tournament page and the team page, top to bottom:
   1. the state (Setup / Round N match / Review / Finished, round N of M, a countdown);
   2. the live map for the current match (or the last round's replay in review);
   3. the teams with their members (live while people file in), a one-click "Join this team",
      your team marked with a link to its page;
   4. the leaderboard (rank, team, rounds won, points; tap a row for the kill columns).
   Use: ArenaSidebar.mount(asideElement, {tournamentId, team}) -> {refresh()}.
   Reads GET /api/public/tournament, /api/tournaments/<id>/teams and /api/tournaments/<id>; joins with
   POST /api/tournaments/<id>/join {name, team}; remembers you in localStorage arena_me
   ({name, tournament_id, team}, CONTRACT.md). Pure helpers are exported for node tests. */
(function (root) {
  const TEAMS_EVERY_MS = 5000, BOARD_EVERY_MS = 15000, FINISHED_EVERY_MS = 30000;

  /** The people who joined, over every team. Pure. */
  function joinedCount(teams) {
    return (teams || []).reduce((sum, team) => sum + ((team.members || team.people || []).length), 0);
  }

  /** Is `me` (arena_me) on a team of this tournament? Its slug, else "". Pure. */
  function myTeamIn(me, tournamentId, teams) {
    if (!me || !me.team || me.tournament_id !== tournamentId) return "";
    return (teams || []).some((team) => team.slug === me.team) ? me.team : "";
  }

  /** What each team row shows: its members, room, and which action (join, mine, full, none). Pure. */
  function teamRows(teams, me, tournamentId, isJoinable) {
    const mine = myTeamIn(me, tournamentId, teams);
    return (teams || []).map((team) => {
      const members = team.members || team.people || [];
      const sizeMax = team.size_max || 0;
      const isFull = team.is_full != null ? team.is_full : (sizeMax > 0 && members.length >= sizeMax);
      const action = team.slug === mine ? "mine" : mine || !isJoinable ? "none" : isFull ? "full" : "join";
      const persons = team.persons || members.map((name) => ({ id: "", name }));
      return { slug: team.slug, name: team.name || team.nation || team.slug, color: team.color || "#888",
        members, persons, size: members.length, sizeMax, action,
        href: `/tournaments/${encodeURIComponent(tournamentId)}/team/${encodeURIComponent(team.slug)}` };
    });
  }

  /** "4:05" from seconds (never negative). Pure. */
  function clock(seconds) {
    const s = Math.max(0, Math.ceil(Number(seconds) || 0));
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  }

  /** What the state block says. `status` is /api/public/tournament's tournament (or null), `summary` this
   tournament's summary from /api/tournaments/<id>; `sinceS` = seconds since status was read. Pure. */
  function stateWords(status, summary, tournamentId, sinceS = 0) {
    const sum = summary || {};
    const isCurrent = !!status && status.id === tournamentId;
    const total = (isCurrent && (status.rounds_total || status.rounds_planned)) || sum.rounds_planned || sum.rounds_played || 0;
    const of = total ? ` of ${total}` : "";
    if (!isCurrent || status.stage === "finished" || sum.state === "finished") {
      const played = sum.rounds_played || (isCurrent ? status.revealed_through : 0) || 0;
      return { stage: "Finished", line: `${played} round${played === 1 ? "" : "s"} played`, countdown: "", live: "" };
    }
    if (status.stage === "match") {
      const limit = Number(status.match_min || 0) * 60;
      // match_elapsed_s is unpaused time, the same clock as the runner's cap: it stands still while paused.
      const left = status.match_elapsed_s != null && limit ? limit - status.match_elapsed_s - (status.is_paused ? 0 : sinceS) : null;
      const countdown = left == null ? (status.is_paused ? "Match paused" : "")
        : status.is_paused ? `Match paused · ${clock(left)} left (at most)` : left > 0 ? `${clock(left)} left (at most)` : "ending…";
      return { stage: `Round ${status.round} match`, line: `Round ${status.round}${of}`, countdown, live: "match" };
    }
    if (status.stage === "review") {
      const left = status.review_left_s == null ? null : status.review_left_s - (status.is_paused ? 0 : sinceS);
      const next = status.next_match_round;
      const nextWords = next && total && next > total ? "The tournament ends after this review" : `Round ${next || status.round + 1} starts`;
      const isManual = (status.next_round_mode || sum.next_round_mode) === "manual";
      return { stage: "Review", line: `Round ${status.round}${of} played`,
        countdown: status.is_paused ? "Review paused" : isManual ? (next && total && next > total ? "The tournament ends after this review" : `Waiting for the organiser to start round ${next || status.round + 1}`) : left == null ? "" : `${nextWords} in ${clock(left)}`, live: "review" };
    }
    return { stage: "Setup", line: total ? `${total} rounds planned` : "Not started", countdown: "Waiting for the organiser to start", live: "" };
  }

  const api = { joinedCount, myTeamIn, teamRows, stateWords, clock };
  if (typeof module !== "undefined" && module.exports) { module.exports = api; return; }

  // ---- browser ----------------------------------------------------------------------------------

  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const num = (v) => Number(v || 0).toLocaleString();

  function remembered() {
    try { return JSON.parse(localStorage.getItem("arena_me") || "null"); } catch (_) { return null; }
  }

  async function getJson(url) {
    // livepoll.js (ETag + If-None-Match: unchanged data is a 304) when the page loads it.
    if (root.ArenaLive) return (await root.ArenaLive.getJson(url)).data;
    const controller = typeof AbortController === "function" ? new AbortController() : null;
    const timer = controller ? setTimeout(() => controller.abort(), 12000) : 0;
    try {
      const response = await fetch(url, controller ? { signal: controller.signal } : undefined);
      if (!response.ok) throw new Error("HTTP " + response.status);
      return await response.json();
    } finally { clearTimeout(timer); }
  }

  // One line per team on desktop (name, count, Join); its members open behind a button (always shown on phones).
  function teamRow(row, viewing, open) {
    // ADMIN-INPLACE.md: one <li data-person data-team> per member, with an empty slot the admin's controls fill.
    const listId = `sb-people-${esc(row.slug)}`;
    const isOpen = open.has(row.slug);
    const people = row.persons.length
      ? `<ul class="sb-people" id="${listId}"${isOpen ? "" : " hidden"}>${row.persons.map((person) => `<li class="sb-person" data-person="${esc(person.id)}" data-team="${esc(row.slug)}">` +
        `${esc(person.name)}<span data-admin-slot="person-actions"></span></li>`).join("")}</ul>`
      : `<p class="sb-members k" id="${listId}"${isOpen ? "" : " hidden"}>nobody yet</p>`;
    const room = row.sizeMax ? `${row.size}/${row.sizeMax}` : String(row.size);
    const action = row.action === "join" ? `<button type="button" class="btn sb-join" data-player-only data-team="${esc(row.slug)}">Join</button>`
      : row.action === "mine" ? `<span class="sb-you">You</span>`
      : row.action === "full" ? `<span class="k sb-full">Full</span>` : "";
    const names = row.members.join(", ") || "nobody yet";
    return `<li class="sb-team${row.slug === viewing ? " here" : ""}" style="--c:${esc(row.color)}" data-team="${esc(row.slug)}">` +
      `<div class="sb-top" title="${esc(names)}"><button type="button" class="sb-expand" aria-expanded="${isOpen}" aria-controls="${listId}" ` +
      `aria-label="${esc(row.name)}: ${isOpen ? "hide" : "show"} who is on it">${isOpen ? "▾" : "▸"}</button>` +
      `<a class="sb-name" href="${esc(row.href)}">${esc(row.name)}</a><span class="k sb-room">${room}</span>${action}</div>` +
      people +
      `<form class="sb-ask" data-player-only hidden><label>Your name <input name="name" maxlength="40" autocomplete="nickname" required></label>` +
      `<button class="btn acc" type="submit">Join ${esc(row.name)}</button><p class="sb-err" role="alert"></p></form></li>`;
  }

  function boardRows(rows, mine) {
    if (!rows.length) return `<p class="k">No teams yet.</p>`;
    return `<table class="sb-lb"><thead><tr><th>#</th><th>Team</th><th title="Rounds won">Won</th><th>Pts</th></tr></thead><tbody>` +
      rows.map((r) => `<tr class="sb-row${r.slot === mine ? " me" : ""}" tabindex="0" aria-expanded="false" data-slot="${esc(r.slot)}">` +
        `<td>${esc(r.rank || "")}</td><td><i class="sw" style="background:${esc(r.color || "#888")}"></i>${esc(r.name)}</td>` +
        `<td>${num(r.rounds_won)}</td><td>${num(r.points)}</td></tr>` +
        `<tr class="sb-more" hidden><td></td><td colspan="3">Infantry ${num(r.infantry_killed)} · Civilians ${num(r.civilians_killed)} · Civic centres ${num(r.civic_centres_destroyed)}</td></tr>`).join("") +
      `</tbody></table>`;
  }

  function mount(host, opts) {
    if (!host) return { refresh() {} };
    const tournamentId = (opts && opts.tournamentId) || "";
    const viewing = (opts && opts.team) || "";
    const onTeams = (opts && opts.onTeams) || null;
    host.classList.add("t-side");
    host.setAttribute("aria-label", "Teams and leaderboard");
    host.innerHTML = `<section class="sb-sec sb-state" aria-live="polite"><p class="sb-stage"></p><p class="sb-line k"></p><p class="sb-count-down"></p><p class="sb-live"></p></section>` +
      `<section class="sb-sec" id="sb-teams"><h2>Teams <span class="k sb-count"></span></h2><ul class="sb-teams"><li class="k">Loading…</li></ul><p class="sb-mine" data-player-only></p></section>` +
      `<section class="sb-sec"><h2>Leaderboard</h2><div class="sb-board"><p class="k">Loading…</p></div></section>`;
    const teamsBox = host.querySelector(".sb-teams"), boardBox = host.querySelector(".sb-board");
    let teamsSeen = "", boardSeen = "", isJoinable = false, state = "", sending = false;
    const openTeams = new Set();  // teams whose members are shown: kept across repaints

    let status = null, statusAt = 0, summary = null;
    const stateBox = host.querySelector(".sb-state");
    function paintState() {
      const words = stateWords(status, summary, tournamentId, (Date.now() - statusAt) / 1000);
      stateBox.querySelector(".sb-stage").innerHTML = `<span class="sb-badge ${esc(words.stage.split(" ")[0].toLowerCase())}">${esc(words.stage)}</span>`;
      stateBox.querySelector(".sb-line").textContent = words.line;
      stateBox.querySelector(".sb-count-down").textContent = words.countdown;
      const round = status && status.round;
      stateBox.querySelector(".sb-live").innerHTML = words.live === "match"
        ? `<a class="btn acc sb-watch" href="/live">● Watch the live map</a>`
        : words.live === "review" && round ? `<a class="btn sb-watch" href="/rounds/${round}?tournament=${encodeURIComponent(tournamentId)}#replay">Replay round ${round}</a>` : "";
    }
    async function refreshState() {
      try {
        // A 304 hands back the last body: its countdowns are as old as that answer, so the clock keeps its time.
        const { data, changed } = root.ArenaLive ? await root.ArenaLive.getJson("/api/public/tournament")
          : { data: await getJson("/api/public/tournament"), changed: true };
        if (changed || !status) { status = data.tournament || null; statusAt = Date.now(); }
        if (status && status.id === tournamentId && status.stage !== "finished") state = state === "finished" ? "" : state;
      } catch (_) { /* keep the last state */ }
      paintState();
    }

    const isAsking = () => !!host.querySelector(".sb-ask:not([hidden])");

    async function refreshTeams() {
      try {
        const data = await getJson(`/api/tournaments/${encodeURIComponent(tournamentId)}/teams`);
        isJoinable = !!data.is_joinable; state = data.state || "";
        if (onTeams) onTeams(data);
        const me = remembered();
        const rows = teamRows(data.teams, me, tournamentId, isJoinable);
        const key = JSON.stringify([rows, isJoinable]);
        if (key === teamsSeen || isAsking()) return;  // never wipe a name being typed
        teamsSeen = key;
        teamsBox.innerHTML = rows.map((row) => teamRow(row, viewing, openTeams)).join("") || `<li class="k">No teams in this tournament yet.</li>`;
        // ADMIN-INPLACE.md: the admin's move/remove controls fill each person's slot again after a repaint.
        document.dispatchEvent(new CustomEvent("arena:rendered", { detail: { page: "sidebar", tournamentId } }));
        host.querySelector(".sb-count").textContent = `· ${joinedCount(data.teams)} joined`;
        const mine = myTeamIn(me, tournamentId, data.teams);
        host.querySelector(".sb-mine").innerHTML = mine && mine !== viewing
          ? `<a class="btn acc" href="/tournaments/${encodeURIComponent(tournamentId)}/team/${encodeURIComponent(mine)}">Open my team →</a>` : "";
      } catch (error) {
        if (!teamsSeen) teamsBox.innerHTML = `<li class="k">The teams could not load (${esc(error.message)}).</li>`;
      }
    }

    async function refreshBoard() {
      try {
        const data = await getJson(`/api/tournaments/${encodeURIComponent(tournamentId)}`);
        summary = data.summary || null;
        paintState();
        const me = remembered();
        const mine = me && me.tournament_id === tournamentId ? me.team : "";
        const html = boardRows(data.leaderboard || [], viewing || mine);
        if (html === boardSeen) return;
        const open = [...boardBox.querySelectorAll(".sb-row[aria-expanded='true']")].map((row) => row.dataset.slot);
        boardSeen = html; boardBox.innerHTML = html;
        open.forEach((slot) => toggle(boardBox.querySelector(`.sb-row[data-slot="${CSS.escape(slot)}"]`)));
      } catch (error) {
        if (!boardSeen) boardBox.innerHTML = `<p class="k">The leaderboard could not load (${esc(error.message)}).</p>`;
      }
    }

    function toggle(row) {
      if (!row) return;
      const isOpen = row.getAttribute("aria-expanded") === "true";
      row.setAttribute("aria-expanded", String(!isOpen));
      row.nextElementSibling.hidden = isOpen;
    }
    boardBox.addEventListener("click", (event) => toggle(event.target.closest(".sb-row")));
    boardBox.addEventListener("keydown", (event) => {
      if ((event.key === "Enter" || event.key === " ") && event.target.closest(".sb-row")) { event.preventDefault(); toggle(event.target.closest(".sb-row")); }
    });


    /** POST a join; on a 429 wait the server's retry_after (1-30 s, plus up to 1 s so a room does not retry in step) and try once more. */
    async function postJoin(url, payload, onWait) {
      const send = () => fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
      const first = await send();
      if (first.status !== 429) return first;
      const reply = await first.clone().json().catch(() => ({}));
      const seconds = Math.min(30, Math.max(1, Number(reply.retry_after || first.headers.get("Retry-After")) || 5));
      if (onWait) onWait(seconds);
      await new Promise((resolve) => setTimeout(resolve, seconds * 1000 + Math.random() * 1000));
      return send();
    }

    async function join(team, name, item) {
      if (sending) return;
      sending = true;
      const err = item.querySelector(".sb-err");
      item.querySelectorAll("button").forEach((b) => { b.disabled = true; });
      try {
        const response = await postJoin(`/api/tournaments/${encodeURIComponent(tournamentId)}/join`, { name, team },
          (seconds) => { err.textContent = `Busy: the room is joining at once. Trying again in ${seconds}s…`; });
        const reply = await response.json().catch(() => ({}));
        if (response.ok && reply.ok) {
          const joined = (reply.team && reply.team.slug) || (reply.person && reply.person.team) || team;
          try { localStorage.setItem("arena_me", JSON.stringify({ name: reply.person.name, tournament_id: reply.tournament_id || tournamentId, team: joined })); } catch (_) { /* private mode */ }
          location.href = reply.team_page || `/tournaments/${encodeURIComponent(tournamentId)}/team/${encodeURIComponent(joined)}`;
          return;
        }
        // A refused name (taken here, or not allowed): ask for one in place.
        const form = item.querySelector(".sb-ask");
        form.hidden = false;
        err.textContent = reply.error || (response.status === 429 ? "Too many tries; wait a moment." : "HTTP " + response.status);
        form.querySelector("input").focus();
      } catch (_) {
        err.textContent = "Could not reach the server. Try again.";
        item.querySelector(".sb-ask").hidden = false;
      } finally {
        sending = false;
        item.querySelectorAll("button").forEach((b) => { b.disabled = false; });
      }
    }

    teamsBox.addEventListener("click", (event) => {
      const expand = event.target.closest(".sb-expand");
      if (expand) {
        const item = expand.closest(".sb-team"), list = document.getElementById(expand.getAttribute("aria-controls"));
        const isOpen = expand.getAttribute("aria-expanded") !== "true";
        expand.setAttribute("aria-expanded", String(isOpen));
        expand.textContent = isOpen ? "▾" : "▸";
        expand.setAttribute("aria-label", `${item.querySelector(".sb-name").textContent}: ${isOpen ? "hide" : "show"} who is on it`);
        if (list) list.hidden = !isOpen;
        if (isOpen) openTeams.add(item.dataset.team); else openTeams.delete(item.dataset.team);
        return;
      }
      const button = event.target.closest(".sb-join");
      if (!button) return;
      const item = button.closest(".sb-team");
      const me = remembered();
      if (me && me.name) { join(button.dataset.team, me.name, item); return; }
      teamsBox.querySelectorAll(".sb-ask").forEach((form) => { if (form.closest(".sb-team") !== item) form.hidden = true; });
      const form = item.querySelector(".sb-ask");
      form.hidden = false;
      form.querySelector("input").focus();
    });
    teamsBox.addEventListener("submit", (event) => {
      event.preventDefault();
      const form = event.target, item = form.closest(".sb-team");
      const name = form.querySelector("input").value.trim().replace(/\s+/g, " ");
      if (name) join(item.dataset.team, name, item);
    });

    const refresh = () => Promise.all([refreshState(), refreshTeams(), refreshBoard()]);
    refresh();
    setInterval(() => { if (!document.hidden && status && status.id === tournamentId) paintState(); }, 1000);
    // Live without a refresh: every 5 s while the tab is visible (30 s once finished: a rename or a late fix
    // still shows), and at once when the tab comes back.
    if (root.ArenaLive) {
      const poll = root.ArenaLive.every(TEAMS_EVERY_MS, async () => {
        await refresh();
        poll.setEvery(state === "finished" ? FINISHED_EVERY_MS : TEAMS_EVERY_MS);
      });
    } else {
      setInterval(() => { if (!document.hidden && state !== "finished") refreshState(); }, TEAMS_EVERY_MS);
      setInterval(() => { if (!document.hidden && state !== "finished") refreshTeams(); }, TEAMS_EVERY_MS);
      setInterval(() => { if (!document.hidden && state !== "finished") refreshBoard(); }, BOARD_EVERY_MS);
    }
    return { refresh };
  }

  root.ArenaSidebar = { ...api, mount };
})(typeof window !== "undefined" ? window : globalThis);
