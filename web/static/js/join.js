/* /join?team=<slug> (the table cards, web/table_cards.py): the team is the table you sit at, so the page asks only
   for your name, joins that team in the current tournament (the one set up, or the one playing: the printed QR codes
   stay valid all day) and lands you on your team page. A full team: say so and offer the nearest team with room. */
const ArenaJoinSeat = {
  /** The team a /join link names (?team=rome), lowercased; "" if none or not a slug. Pure. */
  seatSlug(search) {
    const value = String(new URLSearchParams(search || "").get("team") || "").trim().toLowerCase();
    return /^[a-z]{2,24}$/.test(value) ? value : "";
  },
  /** The team with room nearest to `slug` in the tournament's order (tables sit in that order), then the smallest. Pure. */
  nearestWithRoom(teams, slug) {
    const list = teams || [];
    const at = list.findIndex((team) => team.slug === slug);
    const open = list.map((team, index) => ({ team, index })).filter((row) => !row.team.is_full && row.team.slug !== slug);
    if (!open.length) return null;
    const distance = (row) => (at < 0 ? 0 : Math.abs(row.index - at));
    open.sort((a, b) => distance(a) - distance(b) || (a.team.size || 0) - (b.team.size || 0) || a.index - b.index);
    return open[0].team;
  },
  /** "1 · Rome": people count off 1 to 8 and number N sits at table N (the server's `number`). Pure. */
  teamLabel(team) {
    const name = (team && (team.name || team.nation || team.slug)) || "";
    return team && team.number ? `${team.number} · ${name}` : name;
  },
};
if (typeof module !== "undefined" && module.exports) module.exports = ArenaJoinSeat;

/* /join, in a fixed order (FLOW.md): 1. your name only, checked here and by the server (GET /api/join/name: the
   rules and "already in this tournament"); 2. the tournament (the open ones; one is preselected); 3. a team in it
   with room, or "put me anywhere" (POST /api/tournaments/<id>/join). Nothing later shows before the step before
   it is done. Then the reveal: your team view, its Slack channel and Linear project. The browser remembers you in
   localStorage `arena_me` = {name, tournament_id, team} (CONTRACT.md: the nav's "My team" reads it). */
(function () {
  if (typeof document === "undefined") return;
  const el = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const POLL_MS = 5000;
  const STEPS = ["name-step", "tournament-step", "team-step"];
  let lastPollMs = 0;
  let isSending = false;
  let joined = null;
  let acceptedName = "";
  let tournaments = [];        // the open tournaments (GET /api/join)
  let chosenTournament = "";   // its id, once step 2 is done
  let step = 1;

  // ---- the name (the server's rule, web/team_registry.py parse_person_name, checked as you type) ----
  const NAME_MAX = 24;
  const NAME_ALLOWED = /^@?[\p{L}\p{N}_][\p{L}\p{N}_ .'()\-]*$/u;
  function nameProblem(name) {
    if (!name) return "Enter your name first.";
    if (/\S+@\S+\.\S+/.test(name)) return "No email addresses: a first name or handle is enough.";
    if (name.length > NAME_MAX) return `Names are at most ${NAME_MAX} characters.`;
    if (!NAME_ALLOWED.test(name)) return "Use letters, digits, spaces and . ' - ( ) only (a leading @ is fine).";
    return "";
  }

  function showNameError(text) {
    el("name-error").hidden = !text;
    el("name-error").textContent = text || "";
  }

  function showError(id, text, problems) {
    const box = el(id);
    box.hidden = !text;
    box.innerHTML = esc(text) + (problems && problems.length > 1 ? "<ul>" + problems.map((p) => `<li>${esc(p)}</li>`).join("") + "</ul>" : "");
  }

  // ---- steps -------------------------------------------------------------------------------------
  function showStep(next, push) {
    step = next;
    STEPS.forEach((id, index) => { el(id).hidden = index + 1 !== next; });
    document.querySelectorAll(".join-as").forEach((node) => { node.textContent = acceptedName; });
    if (push && (!history.state || history.state.step !== next)) history.pushState({ step: next }, "", next === 1 ? location.pathname : "#step" + next);
    window.scrollTo(0, 0);
  }

  function noTournament() {
    el("full-title").textContent = "No tournament is open to join";
    el("full-note").textContent = "The organiser opens one before the first match. Try again in a minute.";
    el("full").hidden = false;
    STEPS.forEach((id) => { el(id).hidden = true; });
  }

  async function getJson(url) {
    const response = await fetch(url, { cache: "no-store" });
    const body = await response.json().catch(() => ({}));
    return { response, body };
  }

  // Step 1 → 2. The name is checked against the preselected tournament (usually the only one).
  async function acceptName() {
    if (isSending) return;
    const name = el("join-name").value.trim().replace(/\s+/g, " ");
    const problem = nameProblem(name);
    showNameError(problem);
    if (problem) { el("join-name").focus(); return; }
    isSending = true;
    el("name-next").disabled = true;
    try {
      const target = chosenTournament || (tournaments[0] && tournaments[0].id) || "";
      const { response, body } = await getJson("/api/join/name?name=" + encodeURIComponent(name) + (target ? "&tournament=" + encodeURIComponent(target) : ""));
      if (response.ok && body.ok) {
        acceptedName = body.name || name;
        paintTournaments();
        showStep(2, true);
      } else {
        showNameError(body.error || (response.status === 429 ? "Too many tries from this network; wait a moment." : "Could not check that name. Try again."));
        el("join-name").focus();
      }
    } catch (_) {
      showNameError("Could not reach the server. Try again.");
    }
    isSending = false;
    el("name-next").disabled = false;
  }

  // ---- step 2: the tournament --------------------------------------------------------------------
  const STATE_LABEL = { setup: "Not started yet", live: "Playing now", finished: "Finished" };
  // A tournament by its name (GET /api/tournaments `name`); its date and id, small, only when two share the name.
  let namesById = {};
  const tournamentName = (id) => namesById[id] || "the tournament";
  function tournamentDetail(t) {
    const name = namesById[t.id];
    if (name && tournaments.filter((other) => namesById[other.id] === name).length < 2) return "";
    const when = t.started_at || t.created_at;
    const date = when ? new Date(when).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }) : "";
    return [date, t.id].filter(Boolean).join(" · ");
  }

  function tournamentCard(t) {
    const isOn = t.id === chosenTournament;
    const rounds = t.rounds ? `${t.rounds} rounds` : "";
    const people = `${t.people} ${t.people === 1 ? "person" : "people"} on ${t.team_count} teams`;
    return `<button type="button" role="radio" aria-checked="${isOn}" class="tournament-choice${isOn ? " is-on" : ""}" data-tournament="${esc(t.id)}">` +
      `<span class="tournament-head"><b>${esc(namesById[t.id] || "Tournament")}</b><span class="tag state-${esc(t.state)}">${esc(STATE_LABEL[t.state] || t.state)}</span></span>` +
      (tournamentDetail(t) ? `<small class="k">${esc(tournamentDetail(t))}</small>` : "") +
      `<span class="k">${esc([rounds, people, t.open_teams ? `${t.open_teams} with room` : "every team full"].filter(Boolean).join(" · "))}</span></button>`;
  }

  function paintTournaments() {
    if (!chosenTournament && tournaments.length === 1) chosenTournament = tournaments[0].id;  // preselected, still shown
    el("tournament-picker").innerHTML = tournaments.map(tournamentCard).join("") || "<p class='k'>No tournament is open to join.</p>";
    el("tournament-picker").querySelectorAll("button[data-tournament]").forEach((button) => {
      button.addEventListener("click", () => { chosenTournament = button.dataset.tournament; paintTournaments(); });
    });
    el("tournament-next").disabled = !chosenTournament;
  }

  // Step 2 → 3: the name must also be free in the chosen tournament.
  async function acceptTournament() {
    if (isSending || !chosenTournament) return;
    isSending = true;
    el("tournament-next").disabled = true;
    showError("tournament-error", "");
    try {
      const { response, body } = await getJson("/api/join/name?name=" + encodeURIComponent(acceptedName) + "&tournament=" + encodeURIComponent(chosenTournament));
      if (!(response.ok && body.ok)) {
        isSending = false;
        el("tournament-next").disabled = false;
        if (body.code === "name_taken" || body.code === "invalid") { showStep(1, false); showNameError(body.error); el("join-name").focus(); }
        else showError("tournament-error", body.error || "Could not check your name. Try again.");
        return;
      }
      el("join-in").textContent = tournamentName(chosenTournament);
      showStep(3, true);
      isSending = false;
      lastPollMs = 0;
      await refreshTeams();
    } catch (_) {
      showError("tournament-error", "Could not reach the server. Try again.");
    }
    isSending = false;
    el("tournament-next").disabled = !chosenTournament;
  }

  // ---- step 3: the team --------------------------------------------------------------------------
  function teamCard(team) {
    const people = (team.people || []).map(esc).join(", ") || "<span class='k'>nobody yet</span>";
    const disabled = team.is_full || isSending ? "disabled" : "";
    return `<button type="button" class="team-choice${team.is_full ? " is-full" : ""}" data-team="${esc(team.slug)}" ${disabled}` +
      ` style="--nation:${esc(team.color || "#888")}" aria-label="Join ${esc(team.nation)}${team.is_full ? " (full)" : ""}">` +
      `<span class="team-choice-head"><span class="sw"></span><b>${esc(ArenaJoinSeat.teamLabel(team))}</b>` +
      `<span class="team-size">${team.size}/${team.size_max}${team.is_full ? " · full" : ""}</span></span>` +
      `<span class="members">${people}</span></button>`;
  }

  function paintTeams(status) {
    const teams = status.teams || [];
    el("team-picker").innerHTML = teams.map(teamCard).join("") || "<p class='k'>no teams in this tournament</p>";
    el("team-picker").querySelectorAll("button[data-team]").forEach((button) => {
      button.addEventListener("click", () => send(button.dataset.team));
    });
    const open = teams.filter((team) => !team.is_full).length;
    const allFull = teams.length > 0 && open === 0;
    el("join-room").textContent = allFull ? "every team is full" : `${open} of ${teams.length} teams have room (max ${status.size_max} each)`;
    el("join-anywhere").disabled = allFull || isSending;
    if (allFull) showError("join-error", "Every team in this tournament is full. Ask the organiser: they can make room or move someone.");
  }

  async function refreshTeams() {
    if (step !== 3 || !chosenTournament || joined) return;
    try {
      const { response, body } = await getJson("/api/join?tournament=" + encodeURIComponent(chosenTournament));
      if (response.ok && step === 3 && !joined) paintTeams(body);
    } catch (_) { /* the next poll tries again */ }
  }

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

  async function send(team) {
    if (isSending || !acceptedName || !chosenTournament) return;
    showError("join-error", "");
    isSending = true;
    el("join-anywhere").disabled = true;
    try {
      const response = await postJoin("/api/tournaments/" + encodeURIComponent(chosenTournament) + "/join", { name: acceptedName, team },
        (seconds) => showError("join-error", `Busy: the room is joining at once. Trying again in ${seconds}s…`));
      const reply = await response.json().catch(() => ({ error: "server reply was not JSON" }));
      if (response.ok && reply.ok) reveal(reply);
      else if (response.status === 429) showError("join-error", reply.error || "Too many tries from this network; wait a moment and try again.");
      else if (reply.code === "invalid" || reply.code === "name_taken") { isSending = false; showStep(1, false); showNameError(reply.error || "Pick another name."); el("join-name").focus(); }
      else if (reply.code === "closed" || reply.code === "unknown_tournament") { isSending = false; await loadTournaments(); chosenTournament = ""; paintTournaments(); showStep(2, false); showError("tournament-error", reply.error); }
      else showError("join-error", reply.error || ("HTTP " + response.status), reply.problems);
      if (!joined && reply.teams) paintTeams({ teams: reply.teams, size_max: (reply.teams[0] || {}).size_max });
    } catch (_) {
      showError("join-error", "Could not reach the server. Try again.");
    }
    isSending = false;
    refreshTeams();
  }

  // ---- the reveal --------------------------------------------------------------------------------
  function teamLine(team) {
    return `Your team: ${(team.people || []).map(esc).join(", ")} <span class="k">(${team.size}/${team.size_max})</span>`;
  }

  function reveal(reply) {
    joined = reply;
    STEPS.forEach((id) => { el(id).hidden = true; });
    el("full").hidden = true;
    el("reveal").hidden = false;
    el("reveal").style.setProperty("--nation", (reply.team && reply.team.color) || "#D9561F");
    el("reveal-nation").textContent = `${reply.person.name}, you are ${reply.nation}`;
    el("reveal-team").innerHTML = teamLine(reply.team);
    try {
      const team = (reply.team && reply.team.slug) || "";
      localStorage.setItem("arena_me", JSON.stringify({ name: reply.person.name, tournament_id: reply.tournament_id || "", team }));
      localStorage.setItem("arena_name", reply.person.name);  // the prompt box and /report prefill from these
      localStorage.setItem("arena_team", team);
    } catch (_) { /* private mode */ }
    const link = (id, text, href) => { const a = el(id); if (a) { a.textContent = text || ""; if (href) a.href = href; } };
    el("reveal-page").href = reply.team_page + "#name=" + encodeURIComponent(reply.person.name);  // the team page prefills it
    link("reveal-slack", reply.slack_channel, reply.slack_url);
    link("reveal-linear", reply.linear_project, reply.linear_url);
    if (el("reveal-prompt")) el("reveal-prompt").textContent = reply.prompt || "";
    history.replaceState(null, "", location.pathname);
    window.scrollTo(0, 0);
  }

  // ---- start -------------------------------------------------------------------------------------
  async function loadTournaments() {
    const { response, body } = await getJson("/api/join");
    if (!response.ok) return false;
    tournaments = body.tournaments || [];
    try {  // names come from the tournament list; without it, cards say "Tournament" with the date and id
      const listed = await getJson("/api/tournaments");
      if (listed.response.ok) namesById = Object.fromEntries((listed.body.tournaments || []).filter((t) => t.name).map((t) => [t.id, t.name]));
    } catch (_) { /* fail soft */ }
    return true;
  }

  el("name-form").addEventListener("submit", (event) => { event.preventDefault(); acceptName(); });
  el("join-name").addEventListener("input", () => {
    const name = el("join-name").value.trim();
    showNameError(name ? nameProblem(name) : "");  // live, beside the field; no "enter your name" nag while it is empty
  });
  el("tournament-next").addEventListener("click", acceptTournament);
  el("join-anywhere").addEventListener("click", () => send("anywhere"));
  document.querySelectorAll("[data-back]").forEach((button) => {
    button.addEventListener("click", () => { if (history.state && history.state.step === step) history.back(); else showStep(Number(button.dataset.back), false); });
  });
  window.addEventListener("popstate", (event) => {
    if (joined) return;
    const wanted = (event.state && event.state.step) || 1;
    showStep(Math.min(wanted, step), false);  // back only: never skip ahead past a check
  });
  document.querySelectorAll("[data-copy]").forEach((button) => {
    button.addEventListener("click", async () => {
      const text = el(button.getAttribute("data-copy")).textContent;
      try { await navigator.clipboard.writeText(text); button.textContent = "Copied"; }
      catch (_) { button.textContent = "Select and copy"; }
      setTimeout(() => { button.textContent = button.getAttribute("data-label"); }, 1800);
    });
  });

  // Team fullness is live while you pick: poll step 3 every 5 s while the page is visible.
  setInterval(() => {
    if (step === 3 && document.visibilityState === "visible" && Date.now() - lastPollMs >= POLL_MS) {
      lastPollMs = Date.now();
      refreshTeams();
    }
  }, 1000);

  // Back on this phone after joining: say so, with the way back to your team (joining again is still possible).
  try {
    const me = JSON.parse(localStorage.getItem("arena_me") || "null");
    if (me && me.name && /^[a-z]+$/.test(me.team || "")) {
      const href = me.tournament_id ? `/tournaments/${encodeURIComponent(me.tournament_id)}/team/${me.team}` : `/team/${me.team}`;
      el("join-again").innerHTML = `You joined ${esc(me.team.charAt(0).toUpperCase() + me.team.slice(1))} as <b>${esc(me.name)}</b>` +
        `${me.tournament_id ? ` in ${esc(me.tournament_id)}` : ""}. <a href="${href}#name=${encodeURIComponent(me.name)}">Go to your team →</a>`;
      el("join-again").hidden = false;
    }
  } catch (_) { /* private mode or a bad value */ }
  // ---- /join?team=<slug>: the name only ------------------------------------------------------------
  const seat = ArenaJoinSeat.seatSlug(location.search);
  let seatTeam = seat;           // the team this screen joins (the nearest one, once the table's is full)
  let seatTournament = "";
  let seatTeams = [];

  function seatShow(teams) {
    seatTeams = teams || seatTeams;
    const team = seatTeams.find((t) => t.slug === seatTeam);
    if (!team) return false;
    el("seat-step").style.setProperty("--nation", team.color || "#D9561F");
    el("seat-team").textContent = ArenaJoinSeat.teamLabel(team);
    el("seat-lede").innerHTML = `Type your name and press Enter: you're on <b>${esc(team.name || team.nation)}</b>.`;
    el("seat-go").textContent = `Join ${team.name || team.nation} →`;
    const isFull = team.is_full;
    el("seat-full").hidden = !isFull;
    el("seat-go").hidden = isFull;
    if (isFull) {
      const nearest = ArenaJoinSeat.nearestWithRoom(seatTeams, seatTeam);
      el("seat-full-text").textContent = nearest
        ? `${team.name || team.nation} is full (${team.size}/${team.size_max}). The nearest team with room is ${nearest.name || nearest.nation}.`
        : `${team.name || team.nation} is full, and so is every other team. Ask the organiser: they can make room or move someone.`;
      el("seat-nearest").hidden = !nearest;
      if (nearest) { el("seat-nearest").textContent = `Join ${nearest.name || nearest.nation} instead →`; el("seat-nearest").dataset.team = nearest.slug; }
    }
    return true;
  }

  function seatError(text) {
    el("seat-error").hidden = !text;
    el("seat-error").textContent = text || "";
  }

  function seatGo(reply) {
    const team = (reply.team && reply.team.slug) || seatTeam;
    try {
      localStorage.setItem("arena_me", JSON.stringify({ name: reply.person.name, tournament_id: reply.tournament_id || "", team }));
      localStorage.setItem("arena_name", reply.person.name);
      localStorage.setItem("arena_team", team);
    } catch (_) { /* private mode */ }
    location.replace(reply.team_page + "#name=" + encodeURIComponent(reply.person.name));
  }

  async function seatJoin(team) {
    if (isSending) return;
    const name = el("seat-name").value.trim().replace(/\s+/g, " ");
    const problem = nameProblem(name);
    seatError(problem);
    if (problem) { el("seat-name").focus(); return; }
    isSending = true;
    el("seat-go").disabled = el("seat-nearest").disabled = true;
    try {
      const url = seatTournament ? "/api/tournaments/" + encodeURIComponent(seatTournament) + "/join" : "/api/join";
      const response = await postJoin(url, { name, team }, (seconds) => seatError(`Busy: the room is joining at once. Trying again in ${seconds}s…`));
      const reply = await response.json().catch(() => ({}));
      if (response.ok && reply.ok) { seatGo(reply); return; }
      if (reply.code === "team_full" || reply.code === "all_full") { seatError(""); seatTeam = team; seatShow(reply.teams); }
      else if (reply.code === "closed" || reply.code === "unknown_tournament") { await seatLoad(); seatError("The tournament changed just now. Press Join again."); }
      else seatError(reply.error || (response.status === 429 ? "Too many tries from this network; wait a moment." : "Could not join. Try again."));
      el("seat-name").focus();
    } catch (_) {
      seatError("Could not reach the server. Try again.");
    }
    isSending = false;
    el("seat-go").disabled = el("seat-nearest").disabled = false;
  }

  async function seatLoad() {
    const { response, body } = await getJson("/api/join");
    if (!response.ok) return "error";
    const open = body.tournaments || [];
    if (!open.length) return "none";
    seatTournament = open[0].id;  // the current tournament: the newest one not finished
    const teams = seatTournament === body.tournament_id ? body.teams : (await getJson("/api/join?tournament=" + encodeURIComponent(seatTournament))).body.teams;
    return seatShow(teams) ? "ok" : "unknown_team";
  }

  async function startSeat() {
    STEPS.forEach((id) => { el(id).hidden = true; });
    el("seat-step").hidden = false;
    el("seat-name").focus({ preventScroll: true });
    try {
      const me = JSON.parse(localStorage.getItem("arena_me") || "null");
      if (me && me.name && me.team) el("seat-name").value = me.name;  // the same phone again: one tap
    } catch (_) { /* private mode */ }
    const state = await seatLoad().catch(() => "error");
    if (state === "none") { el("seat-step").hidden = true; noTournament(); return; }
    if (state === "unknown_team") {  // a card from another tournament's teams: the usual picker, with a word why
      el("seat-step").hidden = true;
      showStep(1, false);
      el("join-again").textContent = `There is no team called ${seat} in this tournament: pick one below.`;
      el("join-again").hidden = false;
      loadTournaments().catch(() => {});
      return;
    }
    if (state === "error") seatError("Could not reach the server. Type your name and press Join anyway.");
  }

  el("seat-form").addEventListener("submit", (event) => { event.preventDefault(); seatJoin(seatTeam); });
  el("seat-nearest").addEventListener("click", () => { const team = el("seat-nearest").dataset.team; if (team) { seatTeam = team; seatShow(); seatJoin(team); } });
  el("seat-name").addEventListener("input", () => {
    const name = el("seat-name").value.trim();
    seatError(name ? nameProblem(name) : "");
  });

  if (location.hash) history.replaceState(null, "", location.pathname + location.search);  // a reload starts at step 1
  if (seat) { startSeat(); return; }
  el("join-name").focus({ preventScroll: true });
  loadTournaments().then((ok) => { if (ok && !tournaments.length) noTournament(); }).catch(() => {});
})();
