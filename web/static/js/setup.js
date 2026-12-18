/* /setup (web/setup_page.py): the Mac / Windows / Linux tabs (picked from the browser), Copy buttons, the "Done"
   ticks (kept in this browser), step 1: your name, and the site puts you on a team (POST /api/tournaments/<id>/join
   with team "anywhere": one of the emptiest, at random), shown big with its Slack channel and Linear project;
   from then on every step shows that team's own links (its Slack channel, its Linear project); step 7: say hi in
   the team's Slack channel; then the "You're ready" box with the setup prompt, its team filled in.
   Remembers you like /join does (localStorage arena_me). */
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
  promptFor(template, teamName, name) {
    return String(template || "").split("<your team>").join(teamName || "<your team>").split("<your name>").join(name || "<your name>");
  },
  /** The team ?team=<slug> names, if it is one of `slugs`; "" otherwise. Pure. */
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
  /** The team this browser joined: the one listing its name now (the organiser may have moved it), else the one
      it joined. Pure. */
  myTeam(teams, me) {
    const name = String((me && me.name) || "").trim().toLowerCase();
    const list = teams || [];
    return list.find((t) => (t.members || []).some((m) => String(m).trim().toLowerCase() === name))
      || list.find((t) => t.slug === (me && me.team)) || null;
  },
  /** Step 1, the same name already in the tournament (case and spaces ignored). Pure. */
  sameNameText(takenBy, teamName) {
    return `There's already ${/^[aeiou]/i.test(takenBy) ? "an" : "a"} ${takenBy} on ${teamName}. Is that you?`;
  },
  /** "No, I'm someone else": how to make the name unique. Pure. */
  initialHint(name, suggestion) {
    return `Add your last initial, e.g. ${suggestion || `${name} R.`}`;
  },
  /** The first message for the team's Slack channel. Pure. */
  helloText(teamName, name) {
    return `Hi ${teamName}! I'm ${name}, ready to play.`;
  },
  /** Can this browser join now? The newest open tournament's id, or "" (the organiser hasn't opened one). Pure. */
  openTournament(payload) {
    const open = (payload && payload.tournaments) || [];
    return open.length ? String(open[0].id || "") : "";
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

  // ---- Step 1: your name; the site puts you on a team ----------------------------------------------
  let tournamentId = "";
  let isSending = false;
  const promptTemplate = el("su-prompt") ? el("su-prompt").textContent : "";

  function showError(text) { el("su-error").hidden = !text; el("su-error").textContent = text || ""; }

  function setClosed(isClosed) {  // no open tournament: say so, keep the form locked until one opens
    el("su-closed").hidden = !isClosed;
    el("su-go").disabled = isClosed || isSending;
  }

  function showTeamWords(team) {  // every later step: the team's own Slack channel and Linear project
    document.querySelectorAll(".su-team-slug").forEach((node) => { node.textContent = team.slug; });
    document.querySelectorAll(".su-channel-link").forEach((link) => { link.href = team.slack_channel_url || team.slack_url || link.href; });
    const linear = document.querySelector(".su-linear-project");
    if (linear && team.linear_url) { linear.href = team.linear_url; linear.textContent = `your team's project, ${team.linear_project || team.name}`; }
  }

  function teamPage(me, team) {
    return me.tournament_id ? `/tournaments/${encodeURIComponent(me.tournament_id)}/team/${team.slug}#name=${encodeURIComponent(me.name)}` : `/team/${team.slug}`;
  }

  function onTeam(me, team) {
    const color = team.color || "#D9561F";
    el("su-join").hidden = true;
    el("su-closed").hidden = true;
    const box = el("su-onteam");
    box.hidden = false;
    box.style.setProperty("--c", color);
    box.style.setProperty("--ink", ArenaSetup.inkOn(color));
    el("su-team-name").textContent = team.name;
    el("su-onteam-who").textContent = `Welcome, ${me.name}.`;  // Mason: the box says only this, and the two links
    el("su-same").hidden = true;
    el("su-find").hidden = true;
    el("su-find-open").parentElement.hidden = true;
    const channel = team.slack_channel || `#team-${team.slug}`;
    el("su-team-channel").textContent = channel;
    el("su-team-channel").href = team.slack_channel_url || team.slack_url || "#";
    el("su-team-linear").textContent = team.linear_project || `${team.name}'s project`;
    el("su-team-linear").href = team.linear_url || "https://linear.app";
    // Step 7: say hi.
    el("su-hello-wait").hidden = true;
    el("su-hello").hidden = false;
    el("su-slack-open").textContent = `Open ${channel}`;
    el("su-slack-open").href = team.slack_channel_url || team.slack_url || "#";
    el("su-slack-open").style.setProperty("--c", color);
    el("su-slack-open").style.setProperty("--ink", ArenaSetup.inkOn(color));
    el("su-hello-text").textContent = ArenaSetup.helloText(team.name, me.name);
    // Then: you're ready.
    el("su-ready").hidden = false;
    el("su-ready").style.setProperty("--c", color);
    el("su-ready-team").textContent = `· ${me.name}, ${team.name} ✓`;
    el("su-prompt").textContent = ArenaSetup.promptFor(promptTemplate, team.name, me.name);
    el("su-ready-team-page").href = teamPage(me, team);
    showTeamWords(team);
    const tick = document.querySelector('[data-done="join"]');
    if (tick && !tick.checked) { tick.checked = true; tick.dispatchEvent(new Event("change")); }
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
    if (!tournamentId) { setClosed(true); return; }
    isSending = true; el("su-go").disabled = true; showError("");
    try {
      const response = await postJoin(`/api/tournaments/${encodeURIComponent(tournamentId)}/join`, { name, team: "anywhere" });
      const reply = await response.json().catch(() => ({}));
      if (response.ok && reply.ok) {
        const me = { name: reply.person.name, tournament_id: reply.tournament_id || "", team: reply.team.slug };
        write("arena_me", me);
        try { localStorage.setItem("arena_name", me.name); localStorage.setItem("arena_team", me.team); } catch (_) { /* private mode */ }
        onTeam(me, reply.team);
      } else {
        if (reply.code === "name_taken" && reply.taken_by && reply.team) { askSame(name, reply); }
        else {
          showError(reply.code === "all_full" ? "Every team is full. Tell the organiser: they can raise the team size."
            : reply.error || "Could not join. Try again.");
          el("su-name").focus();
        }
      }
    } catch (_) {
      showError("Could not reach the server. Try again.");
    }
    isSending = false; el("su-go").disabled = !tournamentId;
  }

  el("su-join").addEventListener("submit", (event) => { event.preventDefault(); join(); });

  // The name is already in this tournament: the same person on another browser, or someone else?
  function restore(name, team) {
    const me = { name, tournament_id: tournamentId, team: team.slug };
    write("arena_me", me);
    try { localStorage.setItem("arena_name", me.name); localStorage.setItem("arena_team", me.team); } catch (_) { /* private mode */ }
    onTeam(me, team);
  }
  let same = null;
  function askSame(typed, reply) {
    same = { typed, reply };
    el("su-same-text").textContent = ArenaSetup.sameNameText(reply.taken_by, reply.team.name);
    el("su-same").hidden = false;
    el("su-same-yes").focus();
  }
  el("su-same-yes").addEventListener("click", () => { if (same) restore(same.reply.taken_by, same.reply.team); });
  el("su-same-no").addEventListener("click", () => {
    if (!same) return;
    el("su-same").hidden = true;
    showError(ArenaSetup.initialHint(same.typed, same.reply.suggestion));
    el("su-name").value = same.typed + " ";
    el("su-name").focus();
  });

  // Already joined (another browser, or forgot the team)? The teams' members, names only; click yours.
  async function openFind() {
    const box = el("su-find");
    const isOpen = box.hidden;
    box.hidden = !isOpen;
    el("su-find-open").setAttribute("aria-expanded", String(isOpen));
    if (!isOpen || !tournamentId) return;
    const esc = (text) => String(text).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
    const teams = await teamsOf(tournamentId).catch(() => []);
    findTeams = teams;
    el("su-find-list").innerHTML = teams.filter((t) => (t.members || []).length).map((t) =>
      `<div class="su-find-team" style="--c:${esc(t.color || "#888")};--ink:${ArenaSetup.inkOn(t.color)}"><b>${esc(t.name)}</b>` +
      t.members.map((m) => `<button type="button" data-team="${esc(t.slug)}" data-name="${esc(m)}">${esc(m)}</button>`).join("") + "</div>").join("")
      || '<p class="k">Nobody has joined yet.</p>';
  }
  let findTeams = [];
  el("su-find-open").addEventListener("click", openFind);
  el("su-find-list").addEventListener("click", (event) => {
    const button = event.target.closest("button[data-name]");
    const team = button && findTeams.find((t) => t.slug === button.dataset.team);
    if (team) restore(button.dataset.name, team);
  });

  async function teamsOf(id) {
    const response = await fetch("/api/join?tournament=" + encodeURIComponent(id), { cache: "no-store" });
    return response.ok ? ((await response.json()).teams || []) : [];
  }

  let waiting = null;
  async function load() {
    try {
      const response = await fetch("/api/join", { cache: "no-store" });
      tournamentId = ArenaSetup.openTournament(await response.json());
    } catch (_) { return; /* fail soft: the steps still read fine */ }
    const me = read("arena_me", null);
    if (me && me.name && me.team && tournamentId && me.tournament_id === tournamentId) {  // this browser joined: same team
      const team = ArenaSetup.myTeam(await teamsOf(tournamentId).catch(() => []), me);
      if (team) { me.team = team.slug; write("arena_me", me); onTeam(me, team); return; }
    }
    setClosed(!tournamentId);
    el("su-find-open").parentElement.hidden = !tournamentId;
    if (tournamentId && /[?&]find=1\b/.test(location.search) && el("su-find").hidden) openFind();
    if (!tournamentId && !waiting) waiting = setInterval(async () => { await load(); if (tournamentId) { clearInterval(waiting); waiting = null; } }, 20000);
  }

  try { const me = read("arena_me", null); if (me && me.name) el("su-name").value = me.name; } catch (_) { /* none */ }
  load();
  if (location.hash === "#step-join") {  // a short link (/rome): straight to this step, the cursor in the name box
    const step = el("step-join");
    if (step) step.scrollIntoView({ block: "start" });
    window.addEventListener("load", () => { if (el("su-join").hidden === false) el("su-name").focus({ preventScroll: true }); });
  }
})();
