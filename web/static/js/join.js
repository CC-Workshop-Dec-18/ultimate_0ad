/* /join, in a fixed order. Step 1: your name only, checked here and by the server (GET /api/join/name: the rules
   and "already on a team"). Step 2, only once the name is accepted: pick a team with room, or "put me anywhere".
   Then the reveal: the team page, its Slack channel and Linear project, the Claude Code prompt. */
(function () {
  const el = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const POLL_MS = 5000;
  const POLL_AFTER_JOIN_MS = 20000;
  let lastPollMs = 0;
  let joined = null;
  let isSending = false;
  let acceptedName = "";  // set by step 1; step 2 and its team list exist only once it is

  function teamCard(team) {
    const people = (team.people || []).map(esc).join(", ") || "<span class='k'>nobody yet</span>";
    const disabled = team.is_full || isSending ? "disabled" : "";
    return `<button type="button" class="team-choice${team.is_full ? " is-full" : ""}" data-team="${esc(team.slug)}" ${disabled}` +
      ` style="--nation:${esc(team.color || "#888")}" aria-label="Join ${esc(team.nation)}${team.is_full ? " (full)" : ""}">` +
      `<span class="team-choice-head"><span class="sw"></span><b>${esc(team.nation)}</b>` +
      `<span class="team-size">${team.size}/${team.size_max}${team.is_full ? " · full" : ""}</span></span>` +
      `<span class="members">${people}</span></button>`;
  }

  function paintPicker(status) {
    const teams = status.teams || [];
    el("team-picker").innerHTML = teams.map(teamCard).join("") || "<p class='k'>no teams configured</p>";
    el("team-picker").querySelectorAll("button[data-team]").forEach((button) => {
      button.addEventListener("click", () => send(button.dataset.team));
    });
    const open = teams.filter((team) => !team.is_full).length;
    el("join-room").textContent = status.is_all_full ? "every team is full" : `${open} of ${teams.length} teams have room (max ${status.size_max} each)`;
    el("join-anywhere").disabled = status.is_all_full || isSending;
    if (!joined && status.is_all_full) {
      el("full").hidden = false;
      el("team-step").hidden = true;
    }
  }

  function paintJoinedTeam(status) {
    const team = (status.teams || []).find((t) => t.slug === joined.team.slug);
    if (team) el("reveal-team").innerHTML = teamLine(team);
  }

  function teamLine(team) {
    return `Your team: ${(team.people || []).map(esc).join(", ")} <span class="k">(${team.size}/${team.size_max})</span>`;
  }

  async function refresh() {
    if (!acceptedName && !joined) return;  // no team list before a name is accepted
    try {
      const response = await fetch("/api/join", { cache: "no-store" });
      if (!response.ok) return;
      const status = await response.json();
      if (joined) paintJoinedTeam(status);
      else paintPicker(status);
    } catch (_) { /* try again on the next poll */ }
  }

  // The server's rule (web/team_registry.py parse_person_name), checked as you type so the problem shows
  // next to the name, not under the buttons after a click.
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

  function showError(text, problems) {
    const box = el("join-error");
    box.hidden = false;
    box.innerHTML = esc(text) + (problems && problems.length > 1 ? "<ul>" + problems.map((p) => `<li>${esc(p)}</li>`).join("") + "</ul>" : "");
  }

  function reveal(reply) {
    joined = reply;
    el("name-step").hidden = true;
    el("team-step").hidden = true;
    el("full").hidden = true;
    el("reveal").hidden = false;
    el("reveal").style.setProperty("--nation", (reply.team && reply.team.color) || "#D9561F");
    el("reveal-nation").textContent = `${reply.person.name}, you are ${reply.nation}`;
    el("reveal-team").innerHTML = teamLine(reply.team);
    try {
      localStorage.setItem("arena_name", reply.person.name);
      localStorage.setItem("arena_team", (reply.team && reply.team.slug) || "");  // /report prefills name and team
    } catch (_) { /* private mode */ }
    // Each link on its own: one missing element (an old cached page) must not leave the rest blank.
    const link = (id, text, href) => { const a = el(id); if (a) { a.textContent = text || ""; if (href) a.href = href; } };
    if (el("reveal-page")) el("reveal-page").href = reply.team_page + "#name=" + encodeURIComponent(reply.person.name);  // the team page prefills it
    link("reveal-slack", reply.slack_channel, reply.slack_url);
    link("reveal-linear", reply.linear_project, reply.linear_url);
    if (el("reveal-prompt")) el("reveal-prompt").textContent = reply.prompt || "";
    window.scrollTo(0, 0);
  }

  function showStep(step) {
    el("name-step").hidden = step !== 1;
    el("team-step").hidden = step !== 2;
    window.scrollTo(0, 0);
  }

  function backToName(problem) {
    acceptedName = "";
    showStep(1);
    showNameError(problem || "");
    el("join-name").focus();
  }

  // Step 1 → step 2: the name is checked here, then by the server; only an accepted name opens the team list.
  async function acceptName() {
    if (isSending) return;
    const name = el("join-name").value.trim().replace(/\s+/g, " ");
    const problem = nameProblem(name);
    showNameError(problem);
    if (problem) { el("join-name").focus(); return; }
    isSending = true;
    el("name-next").disabled = true;
    try {
      const response = await fetch("/api/join/name?name=" + encodeURIComponent(name), { cache: "no-store" });
      const reply = await response.json().catch(() => ({}));
      if (response.ok && reply.ok) {
        acceptedName = reply.name || name;
        el("join-as").textContent = acceptedName;
        el("join-error").hidden = true;
        showStep(2);
        if (history.state === null || history.state.step !== 2) history.pushState({ step: 2 }, "", "#team");
        lastPollMs = 0;
        isSending = false;
        await refresh();
      } else {
        showNameError(reply.error || (response.status === 429 ? "Too many tries from this network; wait a moment." : "Could not check that name. Try again."));
        el("join-name").focus();
      }
    } catch (_) {
      showNameError("Could not reach the server. Try again.");
    }
    isSending = false;
    el("name-next").disabled = false;
  }

  async function send(team) {
    if (isSending || !acceptedName) return;
    el("join-error").hidden = true;
    isSending = true;
    el("join-anywhere").disabled = true;
    try {
      const response = await fetch("/api/join", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: acceptedName, team }),
      });
      const reply = await response.json().catch(() => ({ error: "server reply was not JSON" }));
      if (response.ok && reply.ok) reveal(reply);
      else if (response.status === 429) showError(reply.error || "Too many tries from this network; wait a moment and try again.");
      else if (reply.code === "invalid" || reply.code === "name_taken") backToName(reply.error || "Pick another name.");  // taken a moment ago
      else showError(reply.error || ("HTTP " + response.status), reply.problems);
      if (!joined && reply.teams) paintPicker({ teams: reply.teams, size_max: (reply.teams[0] || {}).size_max, is_all_full: reply.teams.every((t) => t.is_full) });
    } catch (_) {
      showError("Could not reach the server. Try again.");
    }
    isSending = false;
    refresh();
  }

  // Enter in the name field goes to step 2; it never places anyone: the team is picked on purpose there.
  el("name-form").addEventListener("submit", (event) => { event.preventDefault(); acceptName(); });
  el("change-name").addEventListener("click", () => { if (history.state && history.state.step === 2) history.back(); else backToName(""); });
  window.addEventListener("popstate", () => { if (!joined && acceptedName) backToName(""); });
  el("join-name").addEventListener("input", () => {
    const name = el("join-name").value.trim();
    showNameError(name ? nameProblem(name) : "");  // live, but no "enter your name" nag while the box is empty
  });
  el("join-anywhere").addEventListener("click", () => send("anywhere"));

  document.querySelectorAll("[data-copy]").forEach((button) => {
    button.addEventListener("click", async () => {
      const text = el(button.getAttribute("data-copy")).textContent;
      try { await navigator.clipboard.writeText(text); button.textContent = "Copied"; }
      catch (_) { button.textContent = "Select and copy"; }
      setTimeout(() => { button.textContent = button.getAttribute("data-label"); }, 1800);
    });
  });

  // Poll while the page is visible: every 5 s while picking (fullness is live), every 20 s after joining.
  function tick() {
    const interval = joined ? POLL_AFTER_JOIN_MS : POLL_MS;
    if (document.visibilityState === "visible" && Date.now() - lastPollMs >= interval) {
      lastPollMs = Date.now();
      refresh();
    }
  }
  document.addEventListener("visibilitychange", tick);
  setInterval(tick, 1000);

  // Back on this phone after joining: say so, with the way back to the team page (joining again is still possible).
  try {
    const name = localStorage.getItem("arena_name") || "";
    const team = localStorage.getItem("arena_team") || "";
    if (name && /^[a-z]+$/.test(team)) {
      el("join-again").innerHTML = `You joined ${esc(team.charAt(0).toUpperCase() + team.slice(1))} as <b>${esc(name)}</b>. <a href="/team/${team}#name=${encodeURIComponent(name)}">Go to your team page →</a>`;
      el("join-again").hidden = false;
    }
  } catch (_) { /* private mode */ }
  if (location.hash === "#team") history.replaceState(null, "", location.pathname);  // a reload starts at step 1
  el("join-name").focus({ preventScroll: true });
  // Every team already full: say so before anyone types a name.
  fetch("/api/join", { cache: "no-store" }).then((r) => (r.ok ? r.json() : null)).then((status) => {
    if (status && status.is_all_full && !joined) { el("full").hidden = false; el("name-step").hidden = true; }
  }).catch(() => {});
})();
