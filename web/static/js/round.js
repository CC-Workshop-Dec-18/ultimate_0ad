/* The round page: everything about a finished round's match, revealed after it ends.
 * /t/<key>/rounds/<n>, /spectator/<key>/rounds/<n>, /admin/<key>/rounds/<n>, or /rounds/<n>.
 * The key comes from the URL, else the one this browser tab already used (sessionStorage). With no key at
 * all the page still shows the revealed round through /api/public/; only the bots' source needs a key. */
(function () {
  const parts = location.pathname.split("/").filter(Boolean);
  const keyed = ["t", "spectator", "admin"].includes(parts[0]);
  const roundAt = keyed ? 3 : 1;
  let key = keyed ? parts[1] : (new URLSearchParams(location.search).get("key") || sessionStorage.getItem("arena_key") || "");
  let roundNo = Number(parts[roundAt]) || 0;
  const base = keyed ? "/" + parts[0] + "/" + parts[1] + "/rounds/" : "/rounds/";
  // /rounds/<n>?tournament=<id>: a round of that tournament (the tournament page and team view link here).
  const tournamentParam = (new URLSearchParams(location.search).get("tournament") || "").trim();
  const tournamentQuery = tournamentParam ? "?tournament=" + encodeURIComponent(tournamentParam) : "";
  // Is the page about another tournament than the one running now? (Known once /api/rounds answers.)
  const isOtherTournament = () => !!tournamentParam && !!tournament && tournament.id !== tournamentParam;
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const num = (v) => (v == null ? "—" : Number(v).toLocaleString());
  const clock = (s) => { s = Math.max(0, Math.round(Number(s) || 0)); return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0"); };
  const PALETTE = ["#e6194b", "#3cb44b", "#4363d8", "#f58231", "#911eb4", "#42d4f4", "#f032e6", "#bfef45"];
  let tournament = null, tournamentAt = 0, shownRound = null;

  function publicPath(path) {
    if (path === "/api/rounds") return "/api/public/tournament";
    return path.replace(/^\/api\/rounds\/(\d+)(\?.*)?$/, "/api/public/rounds/$1$2");
  }

  async function get(path) {
    const r = await fetch(key ? path : publicPath(path), { headers: key ? { "X-Team-Key": key } : {}, cache: "no-store" });
    const d = await r.json().catch(() => ({}));
    return { status: r.status, body: d };
  }

  function paintCountdown() {
    if (!tournament) return;
    if (isOtherTournament()) { $("rp-stage").style.display = "none"; $("rp-count").textContent = ""; return; }
    const left = tournament.review_left_s == null ? null : tournament.review_left_s - (Date.now() - tournamentAt) / 1000;
    // One short line beside the "Round N" pill: what the tournament is doing now (not the same fact three ways).
    const of = tournament.rounds_total ? ` of ${tournament.rounds_total}` : "";
    const here = Number(tournament.round) === roundNo;
    $("rp-stage").style.display = "none";
    const next = tournament.next_match_round || Number(tournament.round) + 1;
    const isManual = tournament.next_round_mode === "manual";  // the organiser starts each round by hand
    $("rp-count").textContent = tournament.is_paused ? "Paused"
      : tournament.stage === "match" ? (here ? `Playing now${of ? " · " + tournament.round + of : ""}` : `Round ${tournament.round}${of} playing now`)
      : tournament.stage === "review" && tournament.rounds_total && next > tournament.rounds_total ? "The tournament ends after this review"
      : tournament.stage === "review" && isManual ? `Waiting for the organiser to start round ${next}`
      : tournament.stage === "review" && left != null ? `Round ${next}${of} starts in ${clock(left)}`
      : tournament.stage === "finished" ? "Tournament finished" : "";
  }

  function paintRoundNav(rows) {
    $("rp-rounds").innerHTML = rows.map((r) =>
      `<a href="${base}${r.round}${tournamentQuery}" class="${r.round === roundNo ? "on" : ""} ${r.is_revealed ? "" : "hidden"}">Round ${r.round}${r.is_revealed ? "" : " (playing)"}</a>`).join("");
  }

  function colorOf(teams) {
    const out = {};
    teams.forEach((t, i) => { out[t.slot] = t.color || PALETTE[i % PALETTE.length]; });
    return out;
  }

  // 0 A.D. R28 civ codes, as the engine names them in its civ data.
  const CIV_NAMES = { athen: "Athenians", brit: "Britons", cart: "Carthaginians", gaul: "Gauls", germ: "Germans", han: "Han Chinese",
    iber: "Iberians", kush: "Kushites", mace: "Macedonians", maur: "Mauryas", pers: "Persians", ptol: "Ptolemies", rome: "Romans",
    sele: "Seleucids", spart: "Spartans" };
  const civName = (code) => CIV_NAMES[code] || code || "";
  function teamName(t) { return t.team ? t.team.name : (t.nation || t.slot); }
  // Under a team's name: its people, the nation if the team has its own name, the civilisation. No repeats.
  function subline(t) {
    const nation = String(t.nation || t.slot || "");
    const own = String(teamName(t)).toLowerCase() !== nation.toLowerCase();
    return [t.team && t.team.members ? t.team.members.join(", ") : "", own ? nation : ""].filter(Boolean).join(" · ");
  }
  function botLabel(t) { return t.version_no ? "v" + t.version_no : "starter"; }
  // "maps/random/mainland" -> "Mainland"
  function mapName(path) {
    const last = String(path || "").split("/").pop().replace(/[_-]+/g, " ");
    return last ? last.charAt(0).toUpperCase() + last.slice(1) : "";
  }
  // Every round is played on the same map (fair, and the reveal teaches the start positions).
  let lastMapNote = "";
  function mapNote(match) {
    if (!match || !match.map) return "";
    return `Same map every round: ${esc(mapName(match.map))}${match.seed != null ? ", seed " + esc(match.seed) : ""}.`;
  }

  function localTime(iso) {
    const when = new Date(iso);
    return isNaN(when) ? "" : when.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  }

  // One card per team: result and the four main numbers. Reads well on a phone; the full table is folded below.
  function teamCards(teams, colors) {
    const cards = teams.map((t) => {
      const won = t.result === "win";
      const who = t.team && t.team.members && t.team.members.length ? `<div class="tc-who">${esc(t.team.members.join(", "))}</div>` : "";
      const metric = (label, value) => `<div class="tc-m"><b>${num(value)}</b><span>${label}</span></div>`;
      return `<div class="team-card${won ? " won" : ""}" style="--team:${esc(colors[t.slot])}">
        <div class="tc-head"><span class="sw" style="background:${esc(colors[t.slot])}"></span><b>${esc(t.nation || t.slot)}</b>
          <span class="tc-result">${won ? "Won" : esc(t.result || "—")}${t.eliminated_t == null ? "" : " · out at " + clock(t.eliminated_t)}</span></div>${who}
        <div class="tc-metrics">${metric("Infantry kills", t.infantry_killed)}${metric("Civilian kills", t.civilians_killed)}${metric("CCs destroyed", t.civic_centres_destroyed)}${metric("Peak pop", t.peak_population != null ? t.peak_population : t.pop_peak)}</div>
      </div>`;
    }).join("");
    return `<div class="team-cards">${cards}</div>`;
  }

  function resultsTable(teams, colors) {
    const rows = teams.map((t) => `<tr>
      <td>${t.placement == null ? "—" : t.placement}</td>
      <td><span class="sw" style="background:${esc(colors[t.slot])}"></span> <b>${esc(teamName(t))}</b>
        <span class="members">${esc(subline(t))}</span></td>
      <td>${esc(t.result || "—")}</td>
      <td><b>${num(t.infantry_killed)}</b></td><td><b>${num(t.civilians_killed)}</b></td><td><b>${num(t.civic_centres_destroyed)}</b></td>
      <td><b>${num(t.round_won)}</b></td><td>${num(t.points)}</td>
      <td>${num(t.units_killed)}/${num(t.units_lost)}</td><td>${num(t.buildings_destroyed)}/${num(t.buildings_lost)}</td>
      <td>${num(t.food_gathered)}</td><td>${num(t.wood_gathered)}</td><td>${num(t.stone_gathered)}</td><td>${num(t.metal_gathered)}</td>
      <td>${num([t.food_spent, t.wood_spent, t.stone_spent, t.metal_spent].some((v) => v != null) ? [t.food_spent, t.wood_spent, t.stone_spent, t.metal_spent].reduce((a, v) => a + (v || 0), 0) : null)}</td>
      <td>${num(t.units_trained)}</td><td>${num(t.buildings_built)}</td><td>${num(t.peak_population != null ? t.peak_population : t.pop_peak)}</td>
      <td>${t.eliminated_t == null ? "—" : clock(t.eliminated_t)}</td><td><a href="#bot-${esc(t.slot)}" data-bot="${esc(t.slot)}">${esc(botLabel(t))}</a></td></tr>`).join("");
    return `<div class="standings-wrap"><table class="standings-table"><tr><th>#</th><th>Team</th><th>Result</th>
      <th title="enemy infantry killed">Infantry kills</th><th title="enemy civilians killed">Civilian kills</th>
      <th title="enemy civic centres destroyed">CCs destroyed</th><th title="round won">Won</th><th title="placement points">Pts</th>
      <th title="units killed / lost">Units K/L</th><th title="buildings destroyed / lost">Bldg K/L</th><th>Food</th><th>Wood</th><th>Stone</th><th>Metal</th>
      <th>Spent</th><th>Trained</th><th>Built</th><th>Peak pop</th><th>Out at</th><th>Bot</th></tr>${rows}</table></div>`;
  }

  function timeline(view) {
    const events = view.timeline || [];
    return `<div class="card"><details class="timeline-fold"><summary><h2>Timeline <span class="secondary">${events.length} events</span></h2></summary><ul class="timeline">${events.map((e) =>
      `<li><time>${clock(e.t)}</time>${esc(e.text)}</li>`).join("") || "<li class='k'>no key events</li>"}</ul></details></div>`;
  }

  function rejectsBlock(view, teams) {
    const rejects = view.rejects || {};
    const blocks = teams.map((t) => {
      const entry = rejects[t.slot];
      if (!entry) return `<details><summary>${esc(teamName(t))}: no rejected orders</summary></details>`;
      return `<details><summary>${esc(teamName(t))}: ${entry.count} rejected order${entry.count === 1 ? "" : "s"}</summary>${entry.rejects.map((r) =>
        `<div class="reject">${clock(r.t)} ${esc(String(r.text || "").replace(/^order rejected: /, ""))}</div>`).join("")}${entry.count > entry.rejects.length ? `<div class="k">… and ${entry.count - entry.rejects.length} more</div>` : ""}</details>`;
    }).join("");
    return `<div class="card rejects"><h2>Rejected orders, every team</h2>${blocks}</div>`;
  }

  function botsBlock(bots) {
    if (!bots) return "";
    const blocks = (bots.bots || []).map((b) => {
      const named = b.team && b.team.name && b.team.name.toLowerCase() !== String(b.nation || b.slot).toLowerCase() ? `${esc(b.team.name)} ` : "";
      const who = b.team ? `${named}<span class="secondary">${esc((b.team.members || []).join(", "))}</span>` : `<span class="secondary">nobody on it yet</span>`;
      const files = (b.files || []).map((f) => f.text == null
        ? `<div class="k">${esc(f.path)} · ${f.bytes} bytes · ${esc(f.note)}</div>`
        : `<div><b>${esc(f.path)}</b> <button type="button" data-copy="${esc(b.slot)}|${esc(f.path)}">Copy</button><pre>${esc(f.text)}</pre></div>`).join("");
      // The organiser seeds every nation with a starter bot; a team's own upload replaces it.
      const seeded = b.source === "starter" || (!b.team && b.uploaded_by === "Organiser");
      const kind = seeded ? "the starter bot" : b.source === "idle" ? "sat out"
        : "upload " + esc((b.sha || "").slice(0, 10)) + (b.uploaded_by ? " by " + esc(b.uploaded_by) : "");
      return `<details id="bot-${esc(b.slot)}"><summary>${esc(b.nation || b.slot)} · ${who} · ${kind}</summary>${files || "<div class='k'>no files</div>"}</details>`;
    }).join("");
    return `<div class="card bots"><h2>Every bot that played this round</h2>${blocks}</div>`;
  }

  // What actually played for a team, under its prompt (the server's "played": prompt | organiser upload | starter | idle | no bot).
  function playedAs(played) {
    return { prompt: "from this prompt", "earlier prompt": "an earlier round's prompt", "organiser upload": "an organiser upload", bot: "an organiser upload",
      starter: "the starter bot", idle: "none (sat out)", "no bot": "none" }[played] || esc(played || "unknown");
  }
  // Every team's prompt for the round (public once the match ends; GET /api/rounds/<n>/prompts).
  function promptsBlock(prompts) {
    if (!prompts || !(prompts.teams || []).length) return "";
    const words = window.ArenaPromptWords;
    const rows = prompts.teams.map((p) => {
      const sent = p.sent ? ` · ${esc(p.by || "someone")} · ${esc(localTime(p.sent))}` : "";
      const name = esc(p.team.charAt(0).toUpperCase() + p.team.slice(1));
      const codeLink = `<a href="#bot-${esc(p.team)}" data-bot="${esc(p.team)}">see the code</a>`;
      const bot = `Bot: ${playedAs(p.played)} · ${codeLink}`;
      const id = `prompt-${esc(p.team)}`;
      if (!p.prompt && p.played === "earlier prompt" && p.bot_round && words) {
        // Nothing new sent: its earlier bot played again; link to the prompt that made it.
        const earlier = `<a href="${base}${p.bot_round}${esc(location.search)}#prompt-${esc(p.team)}">its round ${esc(p.bot_round)} prompt</a>`;
        return `<div class="prompt-none" id="${id}"><b>${name}</b> <span class="k">${esc(words.noNewPromptWords(p.bot_round))} Read ${earlier} · ${codeLink}</span></div>`;
      }
      if (!p.prompt) return `<div class="prompt-none" id="${id}"><b>${name}</b> <span class="k">No prompt for this round. ${bot}</span></div>`;
      const late = p.prompt_bot && words
        ? `<p class="k prompt-bot">${esc(words.notPlayedWords(p.prompt_bot, words.previousBot(p.played, p.bot_round), localTime))} · ${codeLink}</p>`
        : `<p class="k prompt-bot">${bot}</p>`;
      return `<details open id="${id}"><summary><b>${name}</b><span class="secondary">${sent}</span></summary><div class="prompt-text">${esc(p.prompt)}</div>
        ${late}</details>`;
    }).join("");
    return `<div class="card prompts"><h2>Round ${roundNo}: the prompts</h2><p class="k">What each team asked its agent to build this round, and the bot it became.</p>${rows}</div>`;
  }

  async function getPrompts(n) {
    const r = await fetch(`/api/rounds/${n}/prompts${tournamentQuery}`, { cache: "no-store" });
    return { status: r.status, body: await r.json().catch(() => ({})) };
  }

  async function downloadReplay(path, matchId) {
    const r = await fetch(path, { headers: { "X-Team-Key": key } });
    if (!r.ok) { alert("replay: " + ((await r.json().catch(() => ({}))).error || "HTTP " + r.status)); return; }
    const url = URL.createObjectURL(await r.blob());
    const link = document.createElement("a");
    link.href = url; link.download = `arena-${matchId}.zip`;
    document.body.appendChild(link); link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
  }

  async function showRound() {
    if (!roundNo) {
      const done = ((tournament && tournament.revealed_through) || 0);
      if (done) { roundNo = done; history.replaceState(null, "", base + done + location.search); }
      else { $("rp-body").innerHTML = `<div class="card round-hidden"><h2>No round has finished yet</h2><p class="k">Everything about a match opens here when it ends.</p></div>`; return; }
    }
    if ($("rp-title")) $("rp-title").textContent = "Round " + roundNo;
    const through = (tournament && tournament.revealed_through) || 0;
    if (tournament && roundNo > through && !isOtherTournament()) {
      // Not revealed yet: say so plainly, without asking for what the server will refuse (no console errors).
      shownRound = null;
      const playing = tournament.stage === "match" && Number(tournament.round) === roundNo;
      $("rp-body").innerHTML = `<div class="card round-hidden"><h2>Round ${roundNo}</h2><p>${playing
        ? `Round ${roundNo} is playing now. Its map, fights, every team's stats, prompts and bot code open here when the match ends.`
        : `Round ${roundNo} has not been played yet.`}</p><p class="k map-note" id="rp-mapnote">${lastMapNote}</p><p><a href="/live">Watch the match live</a>${through ? ` · <a href="${base}${through}">Round ${through}</a>` : ""}</p></div>`;
      if (!lastMapNote && through) {  // the map is the same every round: read it from the last revealed one
        fetch(`/api/public/rounds/${through}`, { cache: "no-store" }).then((r) => (r.ok ? r.json() : null)).then((body) => {
          lastMapNote = mapNote(body && body.match);
          const note = $("rp-mapnote");
          if (note) note.innerHTML = lastMapNote;
        }).catch(() => {});
      }
      return;
    }
    // Bots and prompts are kept per tournament: always ask for this page's tournament (B6/B7).
    const [view, bots, prompts] = await Promise.all([get(`/api/rounds/${roundNo}${tournamentQuery}`),
      get(`/api/rounds/${roundNo}/bots${tournamentQuery}`), getPrompts(roundNo)]);
    const promptsHtml = prompts.status === 200 ? promptsBlock(prompts.body) : "";
    if (view.status === 409 || view.status === 404 && !view.body.match) {
      shownRound = null;
      $("rp-body").innerHTML = `<div class="card round-hidden"><h2>Round ${roundNo}</h2><p>${esc(view.body.error || "not available yet")}</p></div>` + promptsHtml + (bots.status === 200 ? botsBlock(bots.body) : "");
      return;
    }
    if (view.status !== 200) { $("rp-body").innerHTML = `<p class="k">${esc(view.body.error || "HTTP " + view.status)}</p>`; return; }
    shownRound = roundNo;
    const v = view.body;
    const colors = colorOf(v.teams || []);
    const match = v.match || {};
    lastMapNote = mapNote(match);
    // FLOW-2 polish: prompts first (what each team asked for), then how the round went, the replay, the code.
    $("rp-body").innerHTML = `
      ${promptsHtml}
      <div class="card"><h2>Round ${roundNo} <span class="secondary">${match.duration_s ? clock(match.duration_s) + " game time · " : ""}${match.ended_by === "cap" ? "time cap: decided by the score tiebreak" : match.ended_by === "admin" ? (match.winner ? "ended by the organiser: decided by the score tiebreak" : "stopped by the organiser") : "won by conquest"}</span></h2>
        ${match.map ? `<p class="k map-note">${mapNote(match)}</p>` : ""}
        ${teamCards(v.teams || [], colors)}
        <details class="all-stats"><summary>All stats</summary>${resultsTable(v.teams || [], colors)}</details>
        <p class="tourney-links"><a href="${esc(v.replay || "#")}" id="rp-replay" download>Download the replay (.zip)</a> <span class="k">open it in 0 A.D. 0.28.0</span></p></div>
      <div id="rp-replay-mount"></div>
      ${timeline(v)}
      ${botsBlock(bots.status === 200 ? bots.body : null)}
      ${rejectsBlock(v, v.teams || [])}`;
    // The match, replayed in the same map as /live (replay.js); the rest of the page never waits for it.
    if (window.ArenaReplay) {
      ArenaReplay.mount($("rp-replay-mount"), { round: roundNo, tournament: tournamentParam, teams: v.teams || [] });
      if (location.hash === "#replay") $("rp-replay-mount").scrollIntoView({ block: "start" });
    }
    if (key) $("rp-replay").addEventListener("click", (ev) => { ev.preventDefault(); downloadReplay(v.replay, match.id); });
    document.querySelectorAll("[data-bot]").forEach((link) => link.addEventListener("click", () => {
      const bot = document.getElementById("bot-" + link.dataset.bot);
      if (bot) bot.open = true;
    }));
    document.querySelectorAll("[data-copy]").forEach((button) => button.addEventListener("click", () => {
      const pre = button.parentElement.querySelector("pre");
      if (pre && navigator.clipboard) navigator.clipboard.writeText(pre.textContent).then(() => { button.textContent = "Copied"; });
    }));
  }

  async function refresh() {
    const listing = await get("/api/rounds");
    if (listing.status === 403 && key) { key = ""; sessionStorage.removeItem("arena_key"); return refresh(); }  // a stale key: show the public view
    if (listing.status !== 200) return false;
    tournament = listing.body.tournament;
    tournamentAt = Date.now();
    tournament.revealed_through = listing.body.revealed_through;
    if (isOtherTournament()) {
      // Another tournament's round: a way back to it (its page lists every round).
      $("rp-rounds").innerHTML = `<a href="/tournaments/${encodeURIComponent(tournamentParam)}">← Back to the tournament</a><a class="on" href="${base}${roundNo}${tournamentQuery}">Round ${roundNo}</a>`;
    } else paintRoundNav(listing.body.rounds || []);
    paintCountdown();
    return true;
  }

  (async () => {
    if (await refresh()) await showRound();
    setInterval(paintCountdown, 500);
    setInterval(async () => {
      if (!(await refresh())) return;
      // A round that was still playing opens by itself when its match ends.
      if (shownRound !== roundNo && roundNo && roundNo <= (tournament.revealed_through || 0)) showRound();
    }, 5000);
  })();
})();
