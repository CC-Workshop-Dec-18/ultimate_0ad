/* /join: a person enters their name and picks a nation-team with room (or "put me anywhere"),
   then sees the team key, team page, Slack channel, Linear project and the Claude Code prompt. */
(function () {
  const el = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const POLL_MS = 5000;
  const POLL_AFTER_JOIN_MS = 20000;
  let lastPollMs = 0;
  let joined = null;
  let isSending = false;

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
    if (!joined) {
      el("full").hidden = !status.is_all_full;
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
    el("join-step").hidden = true;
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

  async function send(team) {
    if (isSending) return;
    el("join-error").hidden = true;
    const name = el("join-name").value.trim();
    const problem = nameProblem(name);
    showNameError(problem);
    if (problem) {
      el("join-name").focus();
      return;
    }
    isSending = true;
    el("join-anywhere").disabled = true;
    try {
      const response = await fetch("/api/join", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, team }),
      });
      const reply = await response.json().catch(() => ({ error: "server reply was not JSON" }));
      if (response.ok && reply.ok) reveal(reply);
      else if (response.status === 429) showError(reply.error || "Too many tries from this network; wait a moment and try again.");
      else if (reply.code === "invalid" || reply.code === "name_taken") { showNameError(reply.error || "Pick another name."); el("join-name").focus(); }
      else showError(reply.error || ("HTTP " + response.status), reply.problems);
      if (!joined && reply.teams) paintPicker({ teams: reply.teams, size_max: (reply.teams[0] || {}).size_max, is_all_full: reply.teams.every((t) => t.is_full) });
    } catch (_) {
      showError("Could not reach the server. Try again.");
    }
    isSending = false;
    refresh();
  }

  // Enter in the name field must not place anyone: the person picks a team or "anywhere" on purpose.
  el("join-form").addEventListener("submit", (event) => event.preventDefault());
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
  lastPollMs = Date.now();
  refresh();
  setInterval(tick, 1000);
})();
