/* /setup (web/setup_page.py): the Mac / Windows / Linux tabs (picked from the browser), Copy buttons, the "Done"
   ticks (kept in this browser) and the last step: your name and your table's team (?team=rome, or the short link
   /rome, preselects it), joined in the current tournament (POST /api/tournaments/<id>/join), then the "You're ready"
   box with the setup prompt, its team filled in. Remembers you like /join does (localStorage arena_me). */
const ArenaSetup = {
  /** "mac" | "windows" | "linux": the userAgent string first (Mac / Windows / Linux, CrOS → Linux), then
      navigator.userAgentData.platform ("macOS", "Windows", "Linux", "Chrome OS"), else Mac. The string goes first
      because Chromium reports userAgentData.platform "Windows" whenever the user agent is overridden (DevTools,
      headless tests), while every real browser, reduced user agents included, keeps its OS in the string and it
      agrees with the platform. Whole words only, so "Darwin" or "Edg/" never read as Windows. Pure. */
  osOf(userAgent, platform) {
    const ua = String(userAgent || "");
    if (/\b(Macintosh|Mac OS X|iPhone|iPad)\b/i.test(ua)) return "mac";
    if (/\b(Windows NT|Windows|Win64|Win32)\b/i.test(ua)) return "windows";
    if (/\b(CrOS|Linux|X11|Android)\b/i.test(ua)) return "linux";
    const named = String(platform || "").trim().toLowerCase();
    if (/^mac ?os$|^macintosh$|^mac$/.test(named)) return "mac";
    if (/^windows$/.test(named)) return "windows";
    if (/^linux$|^chrome ?os$|^chromium ?os$|^cros$|^android$/.test(named)) return "linux";
    return "mac";
  },
  /** The setup prompt with the team's name in it. Pure. */
  promptFor(template, teamName) {
    return String(template || "").split("<your team>").join(teamName || "<your team>");
  },
  /** The team ?team=<slug> names, if it is one of `slugs`; "" otherwise. Pure. */
  teamFromSearch(search, slugs) {
    const value = String(new URLSearchParams(search || "").get("team") || "").trim().toLowerCase();
    return (slugs || []).includes(value) ? value : "";
  },
  /** Dark text on a light team colour, white on a dark one (as on the home page and the table cards). Pure. */
  inkOn(color) {
    let raw = String(color || "").replace("#", "");
    if (raw.length === 3) raw = raw.split("").map((c) => c + c).join("");
    const [r, g, b] = [0, 2, 4].map((i) => parseInt(raw.slice(i, i + 2), 16));
    if ([r, g, b].some(Number.isNaN)) return "#ffffff";
    return 0.299 * r + 0.587 * g + 0.114 * b > 160 ? "#1c1c1e" : "#ffffff";
  },
  /** "n of m done". Pure. */
  progressText(done, total) {
    return `${done} of ${total} done`;
  },
  /** A team button: "1 · Rome" (people count off 1 to 8; number N sits at table N). The number from the server,
      else the button's place in the count-off order. Pure. */
  teamLabel(team, slugs) {
    const name = (team && (team.name || team.nation)) || "";
    const number = (team && team.number) || (slugs || []).indexOf(team && team.slug) + 1;
    return number > 0 ? `${number} · ${name}` : name;
  },
};
if (typeof module !== "undefined" && module.exports) module.exports = ArenaSetup;

(function () {
  if (typeof document === "undefined") return;
  const el = (id) => document.getElementById(id);
  const root = el("su");
  const DONE_KEY = "arena_setup_done";
  const read = (key, fallback) => { try { return JSON.parse(localStorage.getItem(key) || "null") || fallback; } catch (_) { return fallback; } };
  const write = (key, value) => { try { localStorage.setItem(key, JSON.stringify(value)); } catch (_) { /* private mode */ } };

  // ---- Mac / Windows / Linux -------------------------------------------------------------------
  function pickOs(os) {
    root.dataset.osPick = os;
    document.querySelectorAll("[data-os-tab]").forEach((tab) => tab.setAttribute("aria-selected", String(tab.dataset.osTab === os)));
  }
  document.querySelectorAll("[data-os-tab]").forEach((tab) => tab.addEventListener("click", () => pickOs(tab.dataset.osTab)));
  pickOs(ArenaSetup.osOf(navigator.userAgent, navigator.userAgentData && navigator.userAgentData.platform));

  // ---- Copy ------------------------------------------------------------------------------------
  async function copy(text) {
    if (navigator.clipboard && window.isSecureContext) return navigator.clipboard.writeText(text);
    const area = document.createElement("textarea");
    area.value = text; area.style.position = "fixed"; area.style.opacity = "0";
    document.body.appendChild(area); area.select();
    try { document.execCommand("copy"); } finally { area.remove(); }
  }
  document.addEventListener("click", (event) => {
    const button = event.target.closest(".su-copy");
    if (!button) return;
    const code = button.parentElement.querySelector("code");
    copy(code ? code.textContent : "").then(() => { button.textContent = "Copied ✓"; }, () => { button.textContent = "Select and copy"; })
      .finally(() => setTimeout(() => { button.textContent = "Copy"; }, 1800));
  });

  // ---- Done ticks and progress -----------------------------------------------------------------
  const boxes = [...document.querySelectorAll("[data-done]")];
  function paintProgress() {
    const done = boxes.filter((box) => box.checked).length;
    el("su-progress").textContent = ArenaSetup.progressText(done, boxes.length);
    boxes.forEach((box) => box.closest(".su-step").classList.toggle("is-done", box.checked));
  }
  const saved = read(DONE_KEY, {});
  boxes.forEach((box) => {
    box.checked = !!saved[box.dataset.done];
    box.addEventListener("change", () => { const now = read(DONE_KEY, {}); now[box.dataset.done] = box.checked; write(DONE_KEY, now); paintProgress(); });
  });
  paintProgress();

  // ---- The last step: your name and your table's team -------------------------------------------
  const slugs = [...document.querySelectorAll(".su-team")].map((b) => b.dataset.team);
  let chosen = ArenaSetup.teamFromSearch(location.search, slugs);
  let tournamentId = "";
  let teams = [];
  let isSending = false;
  const promptTemplate = el("su-prompt") ? el("su-prompt").textContent : "";

  function teamOf(slug) { return teams.find((t) => t.slug === slug) || { slug, name: slug.charAt(0).toUpperCase() + slug.slice(1) }; }

  function paintTeams() {
    document.querySelectorAll(".su-team").forEach((button) => {
      const team = teamOf(button.dataset.team);
      const isPlaying = !teams.length || teams.some((t) => t.slug === button.dataset.team);
      button.hidden = !isPlaying;
      button.style.setProperty("--c", team.color || "#888");
      button.style.setProperty("--ink", ArenaSetup.inkOn(team.color || "#888"));
      button.setAttribute("aria-pressed", String(button.dataset.team === chosen));
      button.disabled = !!team.is_full && button.dataset.team !== chosen;
      button.textContent = ArenaSetup.teamLabel(team, slugs) + (team.is_full ? " (full)" : "");
    });
  }

  function showError(text) { el("su-error").hidden = !text; el("su-error").textContent = text || ""; }

  function showTeamWords(team) {  // the Slack channel name and the Linear project, once we know the team
    document.querySelectorAll(".su-team-slug").forEach((node) => { node.textContent = team.slug; });
    const linear = document.querySelector(".su-linear-project");
    if (linear && team.linear_url) { linear.href = team.linear_url; linear.textContent = `your team's project, ${team.linear_project || team.name}`; }
  }

  function ready(me, team) {
    el("su-join").hidden = true;
    el("su-ready").hidden = false;
    el("su-ready").style.setProperty("--c", team.color || "#D9561F");
    el("su-ready-team").textContent = `· ${me.name}, you're on ${team.name} ✓`;
    el("su-prompt").textContent = ArenaSetup.promptFor(promptTemplate, team.name);
    el("su-team-page").href = me.tournament_id ? `/tournaments/${encodeURIComponent(me.tournament_id)}/team/${team.slug}#name=${encodeURIComponent(me.name)}` : `/team/${team.slug}`;
    showTeamWords(team);
    const box = document.querySelector('[data-done="join"]');
    if (box && !box.checked) { box.checked = true; box.dispatchEvent(new Event("change")); }
  }

  async function postJoin(url, payload) {  // like /join: on a 429 wait retry_after (1-30 s) and try once more
    const send = () => fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload) });
    const first = await send();
    if (first.status !== 429) return first;
    const reply = await first.clone().json().catch(() => ({}));
    const seconds = Math.min(30, Math.max(1, Number(reply.retry_after || first.headers.get("Retry-After")) || 5));
    showError(`Busy: the room is joining at once. Trying again in ${seconds}s…`);
    await new Promise((resolve) => setTimeout(resolve, seconds * 1000 + Math.random() * 1000));
    return send();
  }

  async function join() {
    if (isSending) return;
    const name = el("su-name").value.trim().replace(/\s+/g, " ");
    if (!name) { showError("Type your name first."); el("su-name").focus(); return; }
    if (!chosen) { showError("Click your table's colour."); return; }
    if (!tournamentId) { showError("No tournament is open to join yet. The organiser opens one soon: the other steps don't need it."); return; }
    isSending = true; el("su-go").disabled = true; showError("");
    try {
      const response = await postJoin(`/api/tournaments/${encodeURIComponent(tournamentId)}/join`, { name, team: chosen });
      const reply = await response.json().catch(() => ({}));
      if (response.ok && reply.ok) {
        const me = { name: reply.person.name, tournament_id: reply.tournament_id || "", team: reply.team.slug };
        write("arena_me", me);
        try { localStorage.setItem("arena_name", me.name); localStorage.setItem("arena_team", me.team); } catch (_) { /* private mode */ }
        ready(me, reply.team);
      } else {
        if (reply.teams) { teams = reply.teams; paintTeams(); }
        showError(reply.code === "team_full" ? `${teamOf(chosen).name} is full. Ask your table, or pick the team at the table next to you.`
          : reply.error || "Could not join. Try again.");
      }
    } catch (_) {
      showError("Could not reach the server. Try again.");
    }
    isSending = false; el("su-go").disabled = false;
  }

  document.querySelectorAll(".su-team").forEach((button) => button.addEventListener("click", () => {
    chosen = button.dataset.team; showError(""); paintTeams(); el("su-name").focus();
  }));
  el("su-join").addEventListener("submit", (event) => { event.preventDefault(); join(); });

  async function load() {
    try {
      const response = await fetch("/api/join", { cache: "no-store" });
      const body = await response.json();
      const open = body.tournaments || [];
      tournamentId = open.length ? open[0].id : "";
      teams = tournamentId === body.tournament_id ? (body.teams || []) : [];
      if (tournamentId && !teams.length) teams = ((await (await fetch("/api/join?tournament=" + encodeURIComponent(tournamentId), { cache: "no-store" })).json()).teams) || [];
    } catch (_) { /* fail soft: the steps still read fine */ }
    paintTeams();
    const me = read("arena_me", null);
    if (me && me.name && me.team && (!me.tournament_id || me.tournament_id === tournamentId) && (!chosen || chosen === me.team)) {
      ready(me, teamOf(me.team));
    } else if (!tournamentId) {
      showError("No tournament is open to join yet. Do steps 1 to 6 now; come back to this one when the organiser opens it.");
    }
    if (chosen && el("su-ready").hidden) focusName();
  }

  function focusName() {  // a table link: the cursor in the name box, so typing and Enter is all it takes
    const input = el("su-name");
    if (input && !input.hidden) input.focus({ preventScroll: true });
  }

  try { const me = read("arena_me", null); if (me && me.name) el("su-name").value = me.name; } catch (_) { /* none */ }
  paintTeams();
  load();
  if (chosen) {  // a table link (/rome or /setup?team=rome): straight to the join step, the earlier steps above it
    const step = el("step-join");
    if (step) step.scrollIntoView({ block: "start" });
    focusName();
    window.addEventListener("load", () => { if (el("su-ready").hidden && document.activeElement === document.body) focusName(); });
  }
})();
