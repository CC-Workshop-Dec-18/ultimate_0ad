/* Admin in place (FLOW-2 "Admin = the same site with admin powers", ~/.cache/arena-work/ADMIN-INPLACE.md).
 * The admin uses the same pages as everyone; in a browser that holds the admin key this script turns them into the
 * admin's views (Mason: the admin manages, they don't play):
 *   [data-admin-slot="tournaments-actions"]  /tournaments, top right: QR code · Create tournament
 *   [data-admin-slot="tournament-actions"]   a tournament page: the admin bar (stage, round N of M, countdown, the
 *                                            next action; quiet tools, one primary button, Archive apart) and, in
 *                                            the main area, the admin dashboard: the lobby table (team, players,
 *                                            prompt for the next round, bot) and each finished round's result
 *   [data-admin-slot="person-actions"]       each sidebar member (li[data-person][data-team]): move / remove
 * body.is-admin hides what is only for players ([data-player-only]: Join buttons, How it works, ...).
 * The key: localStorage "arena_admin_key", written when the admin opens /admin/<key> (that page loads this script)
 * or any page with ?key=<admin key> or #admin_key=<admin key> (then stripped from the URL). localStorage is per host
 * and no cookie carries the key (a parent-domain cookie would reach every *.gameplan-science.com app): on an admin.*
 * host the admin bar links to the same page on arena.* with #admin_key=<key>, a URL fragment no server ever sees.
 * It is checked once (GET /api/admin/whoami); a key the server refuses is forgotten. For everyone else nothing
 * happens: the pages load this script only when a key is in the browser. Every confirm is in the page (a <dialog>),
 * never alert()/confirm(). window.ArenaAdmin = {isAdmin(), call(method, path, body)}. Pure parts: node tests. */
(function (root) {
  const STORE = "arena_admin_key";
  const NATION_NAMES = { rome: "Rome", athens: "Athens", sparta: "Sparta", gaul: "Gaul", carthage: "Carthage", persia: "Persia", maurya: "Maurya", britain: "Britain" };
  const BUILDING = new Set(["queued", "writing", "checking"]);

  function plural(n, word) {
    const many = { person: "people", match: "matches" }[word] || word + "s";
    return `${n} ${Number(n) === 1 ? word : many}`;
  }

  function nationName(slug, nations) {
    const found = (nations || []).find((n) => n.slug === slug);
    return (found && found.name) || NATION_NAMES[slug] || String(slug || "").replace(/^./, (c) => c.toUpperCase());
  }

  /** The admin key a URL hands over: /admin/<key>[/...] or ?key=<key>; "" if none. Pure. */
  function keyFromUrl(pathname, search) {
    const parts = String(pathname || "").split("/").filter(Boolean);
    if (parts[0] === "admin" && parts[1]) {
      try { return decodeURIComponent(parts[1]); } catch (_) { return ""; }
    }
    return new URLSearchParams(search || "").get("key") || "";
  }

  /** The key in a URL fragment (#admin_key=<key>), "" if none. Pure. */
  function keyFromHash(hash) {
    return new URLSearchParams(String(hash || "").replace(/^#/, "")).get("admin_key") || "";
  }

  /** The fragment without admin_key=… Pure. */
  function hashWithoutKey(hash) {
    const params = new URLSearchParams(String(hash || "").replace(/^#/, ""));
    if (!params.has("admin_key")) return String(hash || "");
    params.delete("admin_key");
    const rest = params.toString();
    return rest ? "#" + rest : "";
  }

  /** On admin.<domain>: the same page on arena.<domain>, the key in the fragment (never sent to a server); else "". Pure. */
  function arenaHandOver(hostname, protocol, path, key) {
    const host = String(hostname || "").toLowerCase();
    if (!key || !host.startsWith("admin.") || host.split(".").length < 3) return "";
    return `${protocol || "https:"}//arena.${host.slice("admin.".length)}${path || "/"}#admin_key=${encodeURIComponent(key)}`;
  }

  /** admin.<domain>: the host where whoever opens it is the admin (the server decides; this only shows the controls). Pure. */
  function isAdminHostname(hostname) {
    return /^admin\./i.test(String(hostname || ""));
  }

  /** The search string without key=… (so the key never stays in the URL bar). Pure. */
  function searchWithoutKey(search) {
    const params = new URLSearchParams(search || "");
    params.delete("key");
    const rest = params.toString();
    return rest ? "?" + rest : "";
  }

  /** Where a tournament stands for its admin: setup | running | finished | other (not the director's current one). Pure. */
  function tournamentState(maker, tournamentId) {
    const t = (maker && maker.tournament) || {};
    const plan = maker && maker.plan;
    if (!tournamentId || tournamentId !== t.id) return "other";
    if (t.stage === "match" || t.stage === "review") return "running";
    if (t.stage === "finished") return "finished";
    if (plan && plan.id === tournamentId && !plan.started_at && !plan.finished_at && !plan.hidden_at) return "setup";
    return "other";
  }

  function isManual(maker) {
    const t = (maker && maker.tournament) || {};
    return (t.next_round_mode || (maker && maker.plan && maker.plan.next_round)) === "manual";
  }

  /** The admin bar's buttons: {primary, quiet: [], danger}, each {action, label}. Pure. */
  function tournamentButtons(maker, tournamentId) {
    const t = (maker && maker.tournament) || {};
    const state = tournamentState(maker, tournamentId);
    const qr = { action: "qr", label: "QR code" };
    const archive = { action: "archive", label: "Archive" };
    if (state === "setup") return { primary: { action: "start", label: "Start tournament" }, quiet: [{ action: "edit", label: "Edit" }, qr], danger: archive };
    if (state === "running") {
      const quiet = [];
      let primary = null;
      if (t.is_paused) primary = { action: "resume", label: "Resume" };
      else quiet.push({ action: "pause", label: "Pause" });
      if (t.stage === "review") {
        const next = { action: "next", label: `Start round ${(t.round || 0) + 1}` };
        if (isManual(maker) && !primary) primary = next;
        else if (isManual(maker)) quiet.push(next);
        else quiet.push({ action: "next", label: "End review now" });
      }
      return { primary, quiet: quiet.concat([{ action: "edit", label: "Edit" }, qr]), danger: { action: "end", label: "End tournament" } };
    }
    if (state === "finished") return { primary: { action: "zip", label: "Download the zip" }, quiet: [{ action: "edit", label: "Rename" }, qr], danger: archive };
    return { primary: null, quiet: [{ action: "edit", label: "Rename" }, qr], danger: archive };
  }

  /** The bar's words: {stage, detail, countdown (s or null)}. Pure. */
  function barText(maker, tournamentId) {
    const t = (maker && maker.tournament) || {};
    const state = tournamentState(maker, tournamentId);
    const roundOf = `Round ${t.round || 1} of ${t.rounds_total || t.rounds_planned || "?"}`;
    if (state === "setup") return { stage: "Setup", detail: "People are joining. Start when you are ready.", countdown: null };
    if (state === "finished") return { stage: "Finished", detail: `${plural(t.revealed_through || 0, "round")} played`, countdown: null };
    if (state !== "running") return { stage: "Admin", detail: "", countdown: null };
    if (t.stage === "match") return { stage: roundOf, detail: t.is_paused ? "Match paused" : "Match playing · time cap in about", countdown: t.is_paused ? null : t.match_left_s };
    if (t.is_paused) return { stage: roundOf, detail: "Review paused", countdown: null };
    if (isManual(maker)) return { stage: roundOf, detail: `Waiting for the organiser to start round ${(t.round || 0) + 1}`, countdown: null };
    return { stage: roundOf, detail: `Review · round ${(t.round || 0) + 1} starts in`, countdown: t.review_left_s };
  }

  function clockText(seconds) {
    if (seconds == null || !Number.isFinite(Number(seconds))) return "";
    const s = Math.max(0, Math.round(Number(seconds)));
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  }

  /** The Create / Edit form's values → the JSON body, or the reason it is wrong. mode: all | running | name. Pure. */
  function formBody(values, limits) {
    const l = limits || {};
    const name = String(values.name || "").split(/\s+/).filter(Boolean).join(" ");
    if (!name) return { error: "Give the tournament a name, e.g. “Our First Tournament”." };
    if (name.length > (l.max_name_chars || 80)) return { error: `The name is too long: at most ${l.max_name_chars || 80} characters.` };
    const mode = values.mode || "all";
    if (mode === "name") return { body: { name } };
    const nextRound = values.next_round === "manual" ? "manual" : "auto";
    const gameSpeed = GAME_SPEEDS.includes(Number(values.game_speed)) ? Number(values.game_speed) : MAX_GAME_SPEED;
    if (mode === "running") return { body: { name, next_round: nextRound, game_speed: gameSpeed } };
    const teams = values.teams || [];
    const most = l.max_teams || 8;
    if (teams.length < (l.min_teams || 2) || teams.length > most) return { error: `Pick ${l.min_teams || 2} to ${most} teams.` };
    const fields = [
      ["rounds", "Rounds", 1, l.max_rounds || 30, true],
      ["match_min", "Match minutes", l.min_match_min || 1, l.max_match_min || 60, false],
      ["review_min", "Review minutes", l.min_review_min || 0.5, l.max_review_min || 60, false],
      ["team_size", "Team size", 1, l.max_team_size || 20, true],
    ];
    const body = { name, teams: teams.slice(), next_round: nextRound, game_speed: gameSpeed };
    for (const [field, label, low, high, whole] of fields) {
      const raw = values[field], n = Number(raw);
      if (raw === "" || raw == null || !Number.isFinite(n) || n < low || n > high) return { error: `${label} must be ${low} to ${high}.` };
      if (whole && !Number.isInteger(n)) return { error: `${label} must be a whole number.` };
      body[field] = n;
    }
    return { body };
  }

  const GAME_SPEEDS = [1, 2, 4, 8, 16];  // 16 = Max: as fast as the engine holds
  const MAX_GAME_SPEED = 16;
  // Measured (Dec 18): at Max the engine holds about 11x with 2 teams, 9x with 3 and 6x with 8.
  const MEASURED_MAX_SPEED = [[2, 11], [3, 9], [8, 6]];

  function speedLabel(speed) {
    return Number(speed) >= MAX_GAME_SPEED ? "Max" : `${Number(speed)}x`;
  }

  /** The speed the engine actually runs with this many teams: the chosen one, capped by what was measured. Pure. */
  function effectiveSpeed(speed, teamCount) {
    const n = Math.max(2, Math.min(8, Number(teamCount) || 8));
    let measured = MEASURED_MAX_SPEED[MEASURED_MAX_SPEED.length - 1][1];
    for (let i = 0; i + 1 < MEASURED_MAX_SPEED.length; i += 1) {
      const [lowTeams, lowSpeed] = MEASURED_MAX_SPEED[i], [highTeams, highSpeed] = MEASURED_MAX_SPEED[i + 1];
      if (n >= lowTeams && n <= highTeams) { measured = lowSpeed + (highSpeed - lowSpeed) * (n - lowTeams) / (highTeams - lowTeams); break; }
    }
    return Math.min(Number(speed) || MAX_GAME_SPEED, measured);
  }

  /** The admin summary of a plan: '3 rounds · 10-min matches at Max (≈ 60 game-min with 8 teams at Max) · 5-min reviews · you start each round'. Pure. */
  function planSummary(plan) {
    const speed = plan.game_speed || MAX_GAME_SPEED;
    return `${plural(plan.rounds, "round")} · ${plan.match_min}-min matches at ${speedLabel(speed)} (${gameEstimate(plan.match_min, speed, (plan.teams || []).length)}) · ` +
      `${plan.review_min}-min reviews · ${plan.next_round === "manual" ? "you start each round" : "rounds start by themselves"}`;
  }

  /** '≈ 60 game-min with 8 teams at Max' (one match). Pure. */
  function gameEstimate(matchMin, speed, teamCount) {
    const minutes = Math.round(Number(matchMin) * effectiveSpeed(speed, teamCount));
    if (!(minutes > 0)) return "";
    return `≈ ${minutes} game-min with ${plural(Number(teamCount) || 0, "team")} at ${speedLabel(speed)}`;
  }

  function totalMinutes(rounds, matchMin, reviewMin) {
    const r = Number(rounds), m = Number(matchMin), v = Number(reviewMin);
    if (!(r >= 1) || !(m > 0) || !(v >= 0)) return 0;
    return Math.round(r * m + (r - 1) * v);
  }

  /** The lobby table's Prompt cell for a team's agent row: {tone, label}. Pure. */
  function promptCell(row, timeText) {
    if (!row || !row.prompt_id) return { tone: "dim", label: "— not yet" };
    const when = row.sent ? ` at ${timeText ? timeText(row.sent) : row.sent}` : "";
    return { tone: "good", label: `✓ sent${row.by ? " by " + row.by : ""}${when}` };
  }

  /** What plays if the round starts now, when the team has no new ready bot: its newest ready bot from an earlier
   *  round of this tournament (row.kept_round), else the starter bot. Pure. */
  function keptBot(row) {
    return row && row.kept_round ? `Round ${row.kept_round} bot plays again` : "Starter bot plays";
  }

  /** The lobby table's Bot cell: {tone, label}: the bot that will actually play. Pure. */
  function botCell(row) {
    const status = row && row.status;
    if (status === "ready") return { tone: "good", label: "New prompt: ready" };
    if (status === "failed") return { tone: "bad", label: `New prompt failed${row.reason ? ": " + row.reason : ""} · ${keptBot(row)}` };
    if (BUILDING.has(status)) return { tone: "warn", label: `New prompt: ${status === "queued" ? "queued" : status === "writing" ? "writing…" : "testing…"} · if not ready in time: ${keptBot(row)}` };
    return { tone: "dim", label: keptBot(row) };
  }

  /** The plan's teams' rows (from /api/admin/generations), in plan order. Pure. */
  function planRows(planTeams, rows) {
    const byTeam = {};
    (rows || []).forEach((row) => { byTeam[row.team] = row; });
    return (planTeams || []).map((slug) => byTeam[slug] || { team: slug, status: "waiting" });
  }

  /** The readiness line above the Start button: 'Prompts 6/8 · Bots ready 5/8 · Agents online 8/8'. Pure. */
  function readinessLine(rows, watcherOnline) {
    const n = rows.length;
    const prompts = rows.filter((r) => r.prompt_id).length, ready = rows.filter((r) => r.status === "ready").length;
    const online = rows.filter((r) => r.agent_online).length;
    return `Prompts ${prompts}/${n} · Bots ready ${ready}/${n} · ` + (watcherOnline ? `Agents online ${online}/${n}` : "Agents: the team watcher is not running");
  }

  /** Under the Start button: who plays a fallback bot if the round starts now, or "". Pure. */
  function fallbackNote(rows) {
    const waiting = rows.filter((r) => r.status !== "ready");
    const starter = waiting.filter((r) => !r.kept_round).length, kept = waiting.length - starter;
    const parts = [];
    if (kept) parts.push(`${kept} ${kept === 1 ? "team will play its" : "teams will play their"} earlier bot again`);
    if (starter) parts.push(`${starter} ${starter === 1 ? "team will play" : "teams will play"} the starter bot`);
    return parts.join(", ");
  }

  /** A team's way from prompt to bot, for its lobby row: [{tone, label}], oldest first. Pure. */
  function promptSteps(row, timeText) {
    const at = (iso) => (iso ? (timeText ? timeText(iso) : iso) : "");
    if (!row || !row.prompt_id) return [{ tone: "dim", label: "No prompt yet" }];
    const steps = [{ tone: "good", label: `Sent ${at(row.sent)}${row.by ? " by " + row.by : ""}` }];
    if (row.picked_at) steps.push({ tone: "good", label: `Agent picked it up ${at(row.picked_at)}` });
    else if (row.delivered_at) steps.push({ tone: "warn", label: `Delivered ${at(row.delivered_at)}, not picked up yet` });
    else if (row.status !== "ready" && row.status !== "failed") steps.push({ tone: "warn", label: "Not delivered to the agent yet" });
    if (row.stuck) steps.push({ tone: "bad", label: `Stuck: ${row.stuck_reason}` });
    return steps;
  }

  /** Before Start / Start round N (warn, never block): the teams without a ready bot. Pure. */
  function startWarnings(planTeams, peopleByTeam, rows, nations, roundNo, nowMs) {
    const byTeam = {};
    (rows || []).forEach((row) => { byTeam[row.team] = row; });
    const now = nowMs == null ? Date.now() : nowMs;
    const ago = (verb, iso) => {
      const sinceMs = Date.parse(iso || "");
      return Number.isNaN(sinceMs) ? "" : ` (${verb} ${clockText((now - sinceMs) / 1000)} ago)`;
    };
    const warnings = [];
    for (const slug of planTeams || []) {
      const row = byTeam[slug] || {};
      const status = row.status;
      if (status === "ready") continue;
      const name = nationName(slug, nations);
      const previous = `if you start now, its previous bot plays (${row.kept_round ? `its round ${row.kept_round} bot` : "the starter bot"})`;
      // A prompt first, whoever sent it: 'nobody joined' only when there is no prompt either.
      if (status === "writing" || status === "checking") {
        warnings.push(`${name}: new prompt still being written${ago("started", row.picked_at || row.delivered_at || row.sent)}; ${previous}.`);
      } else if (status === "queued" || (row.prompt_id && status !== "failed")) {
        warnings.push(`${name}: new prompt not picked up by its agent yet${ago("sent", row.sent)}; ${previous}.`);
      } else if (status === "failed") {
        warnings.push(`${name}: new prompt failed the checks${row.reason ? ` (${row.reason})` : ""}; ${previous}.`);
      } else if (!(peopleByTeam[slug] || []).length && !row.kept_round) {
        warnings.push(`${name}: nobody joined, the starter bot plays.`);
      } else {
        warnings.push(`${name}: no prompt yet; ${previous}.`);
      }
    }
    return warnings;
  }

  /** The QR maker's presets: [{id, label, url}] (the Slack invite only when there is one). Pure. */
  function qrPresets(origin, tournamentId, slackUrl) {
    const out = [];
    if (tournamentId) out.push({ id: "tournament", label: "This tournament", url: `${origin}/tournaments/${encodeURIComponent(tournamentId)}` });
    out.push({ id: "join", label: "Join page", url: `${origin}/join` });
    if (slackUrl) out.push({ id: "slack", label: "Slack invite", url: slackUrl });
    out.push({ id: "landing", label: "Landing page", url: `${origin}/` });
    return out;
  }

  /** "Teams by table": one tile per team of the plan, its live member count big, empty tables marked. Pure. */
  function tableTiles(planTeams, people, nations, teamSize) {
    const tiles = (planTeams || []).map((slug) => {
      const nation = (nations || []).find((n) => n.slug === slug) || {};
      const count = ((people || {})[slug] || []).length;
      const size = Number(teamSize) || 0;
      return { slug, name: nationName(slug, nations), color: nation.color || "#888", count, size,
               tone: count === 0 ? "empty" : size && count >= size ? "full" : "some" };
    });
    return tiles;
  }

  const ROSTER = "/admin/roster";

  const api = { tableTiles, ROSTER, isAdminHostname, keyFromUrl, searchWithoutKey, keyFromHash, hashWithoutKey, arenaHandOver, tournamentState, tournamentButtons, barText, clockText,
                formBody, totalMinutes, effectiveSpeed, gameEstimate, speedLabel, planSummary, promptCell, botCell, keptBot, startWarnings, planRows, readinessLine, fallbackNote, promptSteps, qrPresets, plural, nationName };
  if (typeof module === "object" && module.exports) module.exports = api;
  if (typeof document === "undefined") return;

  // ---- the key -------------------------------------------------------------------------------------

  const g = root;
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const store = {
    get() { try { return localStorage.getItem(STORE) || ""; } catch (_) { return ""; } },
    set(value) { try { localStorage.setItem(STORE, value); } catch (_) { /* private mode */ } },
    forget() { try { localStorage.removeItem(STORE); } catch (_) { /* private mode */ } },
  };
  const handed = keyFromHash(location.hash) || keyFromUrl(location.pathname, location.search);
  if (handed) store.set(handed);
  const inSearch = !location.pathname.startsWith("/admin/") && /[?&]key=/.test(location.search);
  if (inSearch || keyFromHash(location.hash)) {
    try {
      history.replaceState(history.state, "", location.pathname + (inSearch ? searchWithoutKey(location.search) : location.search) + hashWithoutKey(location.hash));
    } catch (_) { /* old browser */ }
  }
  let admin = false;
  // On the admin host the server makes every request the admin's (web/admin_host.py): no key in the browser at all.
  const onAdminHost = isAdminHostname(location.hostname);
  const authHeader = () => (store.get() ? { "Authorization": "Bearer " + store.get() } : {});

  async function call(method, path, body) {
    const key = store.get();
    if (!key && !onAdminHost) return { ok: false, status: 403, error: "no admin key in this browser" };
    try {
      const r = await fetch(path, { method, cache: "no-store", headers: { ...authHeader(), "Content-Type": "application/json" },
        body: body === undefined ? undefined : JSON.stringify(body) });
      const d = await r.json().catch(() => ({}));
      return { ...d, ok: r.ok && d.ok !== false, status: r.status };
    } catch (_) {
      return { ok: false, status: 0, error: "the web server did not answer: try again" };
    }
  }

  g.ArenaAdmin = { isAdmin: () => admin, call };
  if ((!store.get() && !onAdminHost) || location.pathname.startsWith("/admin/")) return;  // the /admin page only hands the key over

  // ---- state ---------------------------------------------------------------------------------------

  let maker = null, teams = null, generations = null, detail = null, detailFor = "";
  let polledAt = Date.now();
  let toastTimer = 0;
  const timeText = (iso) => {
    const date = new Date(iso);
    return Number.isNaN(date.getTime()) ? "" : date.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  };

  async function refresh() {
    const onTournament = !!document.querySelector('[data-admin-slot="tournament-actions"]');
    const [m, t, gens] = await Promise.all([
      call("GET", "/api/admin/tournament/maker"),
      onTournament ? call("GET", "/api/admin/teams") : Promise.resolve(null),
      onTournament ? call("GET", "/api/admin/generations") : Promise.resolve(null)]);
    if (m.ok !== false && m.tournament) maker = m;
    if (t && t.teams) teams = t;
    if (gens && gens.teams) generations = gens;
    polledAt = Date.now();
    const id = pageTournamentId();
    const revealed = ((maker || {}).tournament || {}).revealed_through || 0;
    if (onTournament && id && detailFor !== `${id}:${revealed}`) {  // round results: again only when a round ends
      try {
        const r = await fetch(`/api/tournaments/${encodeURIComponent(id)}`, { cache: "no-store" });
        if (r.ok) { detail = await r.json(); detailFor = `${id}:${revealed}`; }
      } catch (_) { /* next poll */ }
    }
    fill();
  }

  function peopleByTeam() {
    const out = {};
    for (const team of (teams && teams.teams) || []) out[team.slug] = team.people || [];
    return out;
  }

  function genByTeam() {
    const out = {};
    for (const row of (generations && generations.teams) || []) out[row.team] = row;
    return out;
  }

  function slotTournamentId(slot) {
    return (slot && slot.dataset.tournament) || ((maker && maker.tournament) || {}).id || "";
  }

  function pageTournamentId() {
    const slot = document.querySelector('[data-admin-slot="tournament-actions"]');
    if (slot) return slotTournamentId(slot);
    const match = location.pathname.match(/^\/tournaments\/([^/]+)/);
    return match ? decodeURIComponent(match[1]) : "";
  }

  // ---- shared UI: a dialog, a toast ----------------------------------------------------------------

  const dialog = document.createElement("dialog");
  dialog.className = "ai-dialog";
  dialog.setAttribute("aria-labelledby", "ai-dialog-title");
  dialog.innerHTML = `<form method="dialog" id="ai-dialog-form" novalidate><h2 id="ai-dialog-title"></h2><div id="ai-dialog-body"></div>
    <p class="ai-error" id="ai-dialog-error" role="alert"></p>
    <div class="ai-dialog-buttons"><button value="cancel" type="button" class="btn" id="ai-dialog-cancel">Cancel</button>
    <button value="ok" class="btn acc" id="ai-dialog-ok"></button></div></form>`;
  const toast = document.createElement("div");
  toast.className = "ai-toast";
  toast.setAttribute("role", "status");
  toast.setAttribute("aria-live", "polite");
  document.body.appendChild(dialog);
  document.body.appendChild(toast);
  const $ = (id) => document.getElementById(id);
  let dialogSubmit = null;
  let qrObjectUrl = "";

  function say(text, tone) {
    toast.textContent = text;
    toast.className = "ai-toast show " + (tone || "");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { toast.className = "ai-toast"; }, tone === "bad" ? 7000 : 3500);
  }

  /** Open the in-page dialog. `onOk` returns an error text to keep it open, or "" to close it. */
  function openDialog(title, bodyHtml, okText, onOk, opts) {
    const o = opts || {};
    dialog.classList.toggle("wide", !!o.wide);
    $("ai-dialog-title").textContent = title;
    $("ai-dialog-body").innerHTML = bodyHtml;
    $("ai-dialog-error").textContent = "";
    $("ai-dialog-ok").textContent = okText;
    $("ai-dialog-ok").hidden = !okText;
    $("ai-dialog-ok").className = "btn " + (o.danger ? "danger" : "acc");
    $("ai-dialog-cancel").textContent = okText ? "Cancel" : "Close";
    dialogSubmit = onOk;
    if (!dialog.open) dialog.showModal();
    const first = dialog.querySelector("input[type=text]:not([disabled]), select, #ai-dialog-cancel");
    if (first) first.focus();
  }

  $("ai-dialog-cancel").addEventListener("click", () => dialog.close());
  dialog.addEventListener("close", () => { if (qrObjectUrl) { URL.revokeObjectURL(qrObjectUrl); qrObjectUrl = ""; } });
  $("ai-dialog-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!dialogSubmit) { dialog.close(); return; }
    const ok = $("ai-dialog-ok");
    const submit = dialogSubmit;
    ok.disabled = true;
    try {
      const error = await submit();
      if (error) $("ai-dialog-error").textContent = error;
      else if (dialogSubmit === submit) dialog.close();  // unless it opened the next dialog (Remove → the Create form)
    } finally { ok.disabled = false; }
  });
  dialog.addEventListener("input", () => paintTotal());
  dialog.addEventListener("change", (event) => {
    if (event.target.closest("#ai-nations")) paintTotal();
  });
  dialog.addEventListener("click", (event) => {
    const first = event.target.closest("[data-first]");
    if (first) {
      const n = Number(first.dataset.first);
      dialog.querySelectorAll("#ai-nations input").forEach((input, i) => { input.checked = i < n; });
      paintTotal();
      return;
    }
    const preset = event.target.closest("[data-qr-url]");
    if (preset) { $("ai-qr-text").value = preset.dataset.qrUrl; drawQr(); return; }
    if (event.target.closest("#ai-qr-full")) {
      const box = $("ai-qr-box");
      if (box && box.requestFullscreen) box.requestFullscreen().catch(() => say("Full screen is not allowed here.", "bad"));
      return;
    }
    if (event.target.closest("#ai-qr-png") && qrObjectUrl) {
      const link = document.createElement("a");
      link.href = qrObjectUrl;
      link.download = "qr-code.png";
      document.body.appendChild(link); link.click(); link.remove();
    }
  });

  // ---- the Create / Edit form ----------------------------------------------------------------------

  function formHtml(values, mode) {
    const nations = (maker && maker.nations) || [];
    const picked = new Set(values.teams || []);
    const l = (maker && maker.limits) || {};
    const settings = mode === "all";
    const quick = [2, 4, 6, 8].filter((n) => n <= nations.length).map((n) => `<button type="button" data-first="${n}">${n}</button>`).join("");
    const number = (id, label, value, min, max, step, mode2) =>
      `<label class="ai-field"><span>${label}</span><input id="${id}" type="number" min="${min}" max="${max}" step="${step}" inputmode="${mode2}" value="${esc(value)}"></label>`;
    const manual = values.next_round === "manual";
    const speedNow = GAME_SPEEDS.includes(Number(values.game_speed)) ? Number(values.game_speed) : MAX_GAME_SPEED;
    const speedField = `<label class="ai-field"><span>Game speed</span><select id="ai-speed">${GAME_SPEEDS.map((v) =>
      `<option value="${v}"${v === speedNow ? " selected" : ""}>${speedLabel(v)}</option>`).join("")}</select></label>`;
    return `<div class="ai-form">
      <label class="ai-field"><span>Name</span><input id="ai-name" type="text" maxlength="${l.max_name_chars || 80}" required
        placeholder="Our First Tournament" autocomplete="off" value="${esc(values.name || "")}"></label>
      ${settings ? `<section class="ai-section"><div class="ai-section-head"><span>Teams</span><span class="k" id="ai-team-count"></span></div>
        <div class="ai-quick"><span class="k">Quick pick</span><div class="ai-seg small">${quick}</div></div>
        <div class="ai-teams" id="ai-nations">${nations.map((n) => `<label class="ai-team" style="--c:${esc(n.color || "#888")}">` +
          `<input type="checkbox" value="${esc(n.slug)}"${picked.has(n.slug) ? " checked" : ""}><span class="ai-dot"></span>${esc(n.name)}</label>`).join("")}</div></section>
      <section class="ai-section ai-numbers">
        ${number("ai-rounds", "Rounds", values.rounds, 1, l.max_rounds || 30, 1, "numeric")}
        ${number("ai-match", "Match min", values.match_min, 1, l.max_match_min || 60, 0.5, "decimal")}
        ${speedField}
        ${number("ai-review", "Review min", values.review_min, 0.5, l.max_review_min || 60, 0.5, "decimal")}
        ${number("ai-size", "Team size max", values.team_size, 1, l.max_team_size || 20, 1, "numeric")}
      </section>` : ""}
      ${mode !== "name" ? `<section class="ai-section"><div class="ai-section-head"><span>Next round starts</span></div>
        <div class="ai-seg full" role="radiogroup" aria-label="Next round starts">
          <label><input type="radio" name="ai-next" value="auto"${manual ? "" : " checked"}><span>Automatically after the review</span></label>
          <label><input type="radio" name="ai-next" value="manual"${manual ? " checked" : ""}><span>When I start it</span></label>
        </div></section>` : ""}
      ${mode === "running" ? `<section class="ai-section ai-numbers">${speedField}</section>
        <p class="k">Teams, rounds and minutes are fixed once the tournament has started; the game speed applies from the next match.</p>` : ""}
      ${mode === "name" ? '<p class="k">A finished tournament keeps its settings: only the name can change.</p>' : ""}
      <p class="ai-total" id="ai-total"></p></div>`;
  }

  function formValues(mode) {
    const value = (id) => ($(id) ? $(id).value : "");
    return {
      mode, name: value("ai-name"),
      teams: Array.from(dialog.querySelectorAll("#ai-nations input:checked")).map((input) => input.value),
      rounds: value("ai-rounds"), match_min: value("ai-match"), review_min: value("ai-review"), team_size: value("ai-size"),
      next_round: (dialog.querySelector('input[name="ai-next"]:checked') || {}).value,
      game_speed: value("ai-speed"),
    };
  }

  function paintTotal() {
    if (!$("ai-rounds") || !$("ai-team-count")) return;
    const v = formValues("all");
    $("ai-team-count").textContent = `${v.teams.length} picked`;
    const total = totalMinutes(v.rounds, v.match_min, v.review_min);
    const game = gameEstimate(v.match_min, v.game_speed, v.teams.length);
    $("ai-total").textContent = total ? `Each match ${game || "–"}. About ${total} minutes in all: ${plural(Number(v.rounds), "match")} and a review after each but the last.` : "";
  }

  function createDefaults() {
    const d = (maker && maker.defaults) || {};
    const nations = ((maker && maker.nations) || []).map((n) => n.slug);
    // Every team, every time: nothing carries over from an earlier tournament (a 3-team rehearsal stays 3 teams only).
    return { name: "", teams: nations.length ? nations : (d.teams || []), rounds: d.rounds || 3, match_min: d.match_min || 10,
             review_min: d.review_min || 5, team_size: d.team_size || 5, next_round: d.next_round || "manual", game_speed: d.game_speed || MAX_GAME_SPEED };
  }

  async function openCreate() {
    await refresh();
    if (!maker) { say("The admin data did not load: try again.", "bad"); return; }
    const t = maker.tournament || {};
    const current = tournamentState(maker, t.id);
    if (current === "running") {
      openDialog("Create a tournament", `<p><b>End the running tournament first.</b></p><p>${esc(t.name || "The tournament")} is on round ${esc(t.round)} of ${esc(t.rounds_total)}.</p>`,
        "End tournament", () => endTournament(), { danger: true });
      return;
    }
    if (current === "setup") {
      const plan = maker.plan;
      // One tournament at a time: replacing the one in Setup archives it (never deleted; a started one is never touched).
      openDialog("Create a tournament", `<p>There's a tournament that hasn't started yet: <b>${esc(plan.name || t.name || "unnamed")}</b>. Remove it and make a new one?</p>` +
        `<p class="k">It leaves the list with its people and prompts; nothing is deleted.</p>`, "Remove and create new", async () => {
        const d = await call("POST", `/api/admin/tournaments/${encodeURIComponent(plan.id)}/archive`);
        if (!d.ok) return d.error || "Not removed.";
        await refresh();
        openCreateForm();
        return "";
      }, { danger: true });
      return;
    }
    openCreateForm();
  }

  function openCreateForm() {
    openDialog("Create a tournament", formHtml(createDefaults(), "all"), "Create tournament", async () => {
      const parsed = formBody(formValues("all"), maker.limits);
      if (parsed.error) return parsed.error;
      const d = await call("POST", "/api/admin/tournament/new", parsed.body);
      if (!d.ok) return d.error || "Not created.";
      location.href = `/tournaments/${encodeURIComponent(d.plan.id)}`;
      return "";
    }, { wide: true });
    paintTotal();
  }

  function openEdit(tournamentId) {
    const state = tournamentState(maker, tournamentId);
    const plan = maker.plan && maker.plan.id === tournamentId ? maker.plan : null;
    const heading = document.querySelector(".t-head h1, .t-title, h1");
    const nameNow = (plan && plan.name) || (state !== "other" && maker.tournament.name) || (heading ? heading.textContent.trim() : "");
    const mode = state === "setup" ? "all" : state === "running" ? "running" : "name";
    const values = { ...(plan || createDefaults()), name: nameNow, next_round: (plan && plan.next_round) || maker.tournament.next_round_mode || "auto" };
    openDialog(mode === "name" ? "Rename tournament" : "Edit tournament", formHtml(values, mode), mode === "name" ? "Rename" : "Save", async () => {
      const parsed = formBody(formValues(mode), maker.limits);
      if (parsed.error) return parsed.error;
      const d = await call("PATCH", `/api/admin/tournaments/${encodeURIComponent(tournamentId)}`, parsed.body);
      if (!d.ok) return d.error || "Not saved.";
      say(mode === "name" ? "Renamed." : "Saved.", "good");
      setTimeout(() => location.reload(), 400);  // the page shows the new name and settings
      return "";
    }, { wide: mode === "all" });
    paintTotal();
  }

  // ---- the QR maker --------------------------------------------------------------------------------

  function openQr(tournamentId) {
    const presets = qrPresets(location.origin, tournamentId, maker && maker.slack_invite_url);
    openDialog("QR code", `<div class="ai-qr-maker">
      <div class="ai-seg small ai-presets">${presets.map((p) => `<button type="button" data-qr-url="${esc(p.url)}">${esc(p.label)}</button>`).join("")}</div>
      <label class="ai-field"><span>Text or link</span><input id="ai-qr-text" type="text" value="${esc(presets[0].url)}" autocomplete="off"></label>
      <div class="ai-qr-box" id="ai-qr-box"><img id="ai-qr-img" alt="QR code"><p id="ai-qr-url"></p></div>
      <div class="ai-qr-tools"><button type="button" class="btn" id="ai-qr-full">Full screen</button><button type="button" class="btn" id="ai-qr-png">Download PNG</button></div>
      </div>`, "", null, { wide: true });
    let timer = 0;
    $("ai-qr-text").addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(drawQr, 300); });
    drawQr();
  }

  /** The admin's own request (Authorization header), so any text works; the public /api/qr stays links-to-this-site only. */
  async function drawQr() {
    const text = ($("ai-qr-text") || {}).value || "";
    if (!$("ai-qr-img")) return;
    $("ai-qr-url").textContent = text.replace(/^https?:\/\//, "");
    if (!text.trim()) { $("ai-qr-img").removeAttribute("src"); return; }
    try {
      const r = await fetch(`/api/qr?format=png&data=${encodeURIComponent(text)}`, { headers: authHeader(), cache: "no-store" });
      if (!r.ok) { $("ai-dialog-error").textContent = (await r.json().catch(() => ({}))).error || "No QR code for that text (too long?)."; return; }
      $("ai-dialog-error").textContent = "";
      if (qrObjectUrl) URL.revokeObjectURL(qrObjectUrl);
      qrObjectUrl = URL.createObjectURL(await r.blob());
      $("ai-qr-img").src = qrObjectUrl;
    } catch (_) { $("ai-dialog-error").textContent = "The QR code did not load: try again."; }
  }

  // ---- actions -------------------------------------------------------------------------------------

  async function action(path, done) {
    const d = await call("POST", path);
    say(d.ok ? done : d.error || "That did not work.", d.ok ? "good" : "bad");
    await refresh();
    return d.ok ? "" : d.error || "That did not work.";
  }

  async function endTournament() {
    const error = await action("/api/admin/tournament/end", "The tournament has ended.");
    if (!error) setTimeout(() => location.reload(), 600);
    return error;
  }

  function warningsHtml(roundNo) {
    const plan = maker.plan || { teams: [] };
    const warnings = startWarnings(plan.teams, peopleByTeam(), (generations && generations.teams) || [], maker.nations, roundNo);
    return warnings.length ? `<p class="ai-warn-title">Not every team has a ready bot (you can still start):</p><ul class="ai-warn">${warnings.map((w) => `<li>${esc(w)}</li>`).join("")}</ul>`
      : "<p>Every team has a ready bot.</p>";
  }

  function startTournament() {
    const plan = maker.plan;
    openDialog("Start the tournament?", `<p><b>${esc(plan.name || "The tournament")}</b>: ${plural(plan.teams.length, "team")}, ${plural(plan.rounds, "round")} of ` +
      `${esc(plan.match_min)} min at ${esc(speedLabel(plan.game_speed || MAX_GAME_SPEED))} (${esc(gameEstimate(plan.match_min, plan.game_speed || MAX_GAME_SPEED, plan.teams.length))}) + ` +
      `${esc(plan.review_min)} min review. Round 1 starts now.</p>${warningsHtml(1)}`, "Start tournament", async () => {
      const error = await action("/api/admin/tournament/start", "Round 1 is starting.");
      if (!error) setTimeout(() => location.reload(), 600);
      return error;
    });
  }

  function startNextRound(label) {
    const t = maker.tournament || {};
    const roundNo = (t.round || 0) + 1;
    if (!isManual(maker)) { action("/api/admin/tournament/next", "The next match is starting."); return; }
    openDialog(`${label}?`, `<p>The review ends and match ${roundNo} starts now.</p>${warningsHtml(roundNo)}`, label,
      () => action("/api/admin/tournament/next", `Round ${roundNo} is starting.`));
  }

  async function resendPrompt(button) {
    button.disabled = true;
    const d = await call("POST", "/api/admin/generations/resend", { team: button.dataset.team });
    say(d.ok ? d.note || "Resent." : d.error || "Not resent.", d.ok ? "good" : "bad");
    await refresh();
  }

  function confirmEnd() {
    const t = maker.tournament || {};
    openDialog("End the tournament?", `<p>${esc(t.name || "The tournament")} ends now, after round ${esc(t.round)}.` +
      (t.stage === "match" ? " The match playing ends too and counts as it stands." : "") + " This cannot be undone.</p>", "End tournament", endTournament, { danger: true });
  }

  function confirmArchive(tournamentId) {
    const setup = tournamentState(maker, tournamentId) === "setup";
    openDialog("Archive this tournament?", `<p>It leaves the Tournaments list. Nothing is deleted: its results stay, and a direct link still opens it.` +
      (setup ? " It is still in Setup: the people who joined it lose it, and it can no longer start." : "") + "</p>", "Archive", async () => {
      const d = await call("POST", `/api/admin/tournaments/${encodeURIComponent(tournamentId)}/archive`);
      if (!d.ok) return d.error || "Not archived.";
      location.href = "/tournaments";
      return "";
    }, { danger: true });
  }

  async function downloadZip(button) {
    button.disabled = true;
    say("Making the zip: this takes a few seconds…");
    try {
      const r = await fetch("/api/admin/tournament/archive.zip", { headers: authHeader(), cache: "no-store" });
      if (!r.ok) { const d = await r.json().catch(() => ({})); say(d.error || "No zip.", "bad"); return; }
      const link = document.createElement("a");
      link.href = URL.createObjectURL(await r.blob());
      link.download = `arena-${(maker.tournament || {}).id || "tournament"}.zip`;
      document.body.appendChild(link); link.click(); link.remove();
      setTimeout(() => URL.revokeObjectURL(link.href), 10000);
      say("Zip downloaded.", "good");
    } catch (_) { say("The zip did not download: try again.", "bad"); } finally { button.disabled = false; }
  }

  // ---- people --------------------------------------------------------------------------------------

  function planTeams() {
    const id = pageTournamentId();
    if (maker && maker.plan && maker.plan.id === id) return maker.plan.teams;
    return Array.from(new Set(Array.from(document.querySelectorAll("li[data-team]")).map((li) => li.dataset.team)));
  }

  function openPerson(personId, team, name) {
    const options = planTeams().filter((slug) => slug !== team)
      .map((slug) => `<option value="${esc(slug)}">${esc(nationName(slug, maker && maker.nations))}</option>`).join("");
    openDialog(name, `<p class="k">On ${esc(nationName(team, maker && maker.nations))}.</p>
      <label class="ai-field"><span>Name</span><input id="ai-rename" maxlength="24" value="${esc(name)}" autocomplete="off" spellcheck="false"></label>
      <label class="ai-field"><span>Move to</span><select id="ai-move-team"><option value="">another team…</option>${options}</select></label>
      <p><button type="button" class="ai-textbtn danger" id="ai-remove">Remove ${esc(name)} from the team</button></p>`, "Save", async () => {
      const target = $("ai-move-team").value;
      const newName = $("ai-rename").value.trim();
      if (!target && newName === name) return "Change the name, or pick a team to move to (or Remove).";
      const done = [];
      if (newName !== name) {
        const d = await call("POST", `/api/admin/people/${encodeURIComponent(personId)}/rename`, { name: newName });
        if (!d.ok) return d.error || "Not renamed.";
        done.push(d.text || "Renamed.");
      }
      if (target) {
        const d = await call("POST", `/api/admin/people/${encodeURIComponent(personId)}/move`, { team: target });
        if (!d.ok) { await refresh(); return d.error || "Not moved."; }
        done.push(d.text || "Moved.");
      }
      say(done.join("; "), "good");
      await refresh();
      return "";
    });
    $("ai-remove").addEventListener("click", () => {
      openDialog(`Remove ${name}?`, `<p>${esc(name)} leaves ${esc(nationName(team, maker && maker.nations))}. They can join again with their name.</p>`, "Remove", async () => {
        const d = await call("DELETE", `/api/admin/people/${encodeURIComponent(personId)}`);
        if (!d.ok) return d.error || "Not removed.";
        say(d.text || "Removed.", "good");
        await refresh();
        return "";
      }, { danger: true });
    });
  }

  // ---- filling the slots ---------------------------------------------------------------------------

  function handOverHtml() {
    const href = arenaHandOver(location.hostname, location.protocol, location.pathname + location.search, store.get());
    return href ? `<a class="ai-handover" href="${esc(href)}" title="Opens this page on the public host with your admin controls">Open on ${esc(location.hostname.replace(/^admin\./, "arena."))}</a>` : "";
  }

  function fillCreate(slot) {
    if (slot.querySelector(".ai-create")) return;
    slot.innerHTML = `<div class="ai-list-actions">${handOverHtml()}<button type="button" class="btn" data-ai="qr">QR code</button>` +
      `<a class="btn" href="${ROSTER}" target="_blank" rel="noopener">Room map</a>` +
      `<button type="button" class="btn acc ai-create">Create tournament</button></div>`;
  }

  function barHtml(id) {
    const buttons = tournamentButtons(maker, id);
    const text = barText(maker, id);
    const button = (b, cls) => `<button type="button" class="${cls}" data-ai="${esc(b.action)}">${esc(b.label)}</button>`;
    return `<div class="ai-bar">
      <div class="ai-state"><span class="ai-tag">Admin</span><b>${esc(text.stage)}</b>
        <span class="ai-detail">${esc(text.detail)}${text.countdown != null ? ' <b class="ai-count" id="ai-count"></b>' : ""}</span></div>
      <div class="ai-actions">${buttons.quiet.map((b) => button(b, "btn quiet") + (b.action === "qr" ? `<a class="btn quiet" href="${ROSTER}" target="_blank" rel="noopener" title="The room map for the projector: each team's table and who is on it, live">Room map</a>` : "")).join("")}${buttons.primary ? button(buttons.primary, "btn acc") : ""}</div>
      ${buttons.danger ? `<div class="ai-danger">${button(buttons.danger, "ai-textbtn danger")}</div>` : ""}
      ${readinessHtml(id)}
      ${handOverHtml() ? `<div class="ai-handover-row">${handOverHtml()}</div>` : ""}</div>`;
  }

  function readinessHtml(id) {
    const state = tournamentState(maker, id);
    const plan = maker.plan;
    if (!generations || !plan || plan.id !== id || (state !== "setup" && state !== "running")) return "";
    const rows = planRows(plan.teams, generations.teams);
    const roundNo = generations.round || 1;
    const note = fallbackNote(rows);
    const stuck = rows.filter((r) => r.stuck).length;
    return `<div class="ai-ready-row" role="status"><b>${esc(readinessLine(rows, !!(generations.summary || {}).watcher_online))}</b>` +
      (stuck ? ` <span class="bad">· ${plural(stuck, "team")} stuck</span>` : "") +
      (note ? ` <span class="k">· Round ${esc(roundNo)}: ${esc(note)}</span>` : "") + "</div>";
  }

  function lobbyHtml(id) {
    const state = tournamentState(maker, id);
    const plan = maker.plan;
    if (!plan || plan.id !== id || (state !== "setup" && state !== "running")) return "";
    const people = peopleByTeam(), rows = genByTeam();
    const roundNo = (generations && generations.round) || 1;
    const joined = plan.teams.reduce((sum, slug) => sum + (people[slug] || []).length, 0);
    const ready = plan.teams.filter((slug) => (rows[slug] || {}).status === "ready").length;
    const body = plan.teams.map((slug) => {
      const nation = (maker.nations || []).find((n) => n.slug === slug) || {};
      const members = people[slug] || [];
      const row = rows[slug] || {};
      const steps = promptSteps(rows[slug], timeText), bot = botCell(rows[slug]);
      const resend = row.stuck || row.status === "failed"
        ? (row.resend_pending ? '<span class="k ai-resend-wait">Resend asked…</span>'
          : `<button type="button" class="btn quiet ai-resend" data-ai="resend" data-team="${esc(slug)}">Resend to agent</button>`) : "";
      const names = members.length ? members.map((p) => `<span class="ai-player">${esc(p.name)}<button type="button" class="ai-person" data-person-id="${esc(p.id)}" ` +
        `data-person-team="${esc(slug)}" data-person-name="${esc(p.name)}" aria-label="Move or remove ${esc(p.name)}" title="Move or remove">⋯</button></span>`).join("")
        : '<span class="k">nobody yet</span>';
      return `<tr class="${row.stuck ? "ai-stuck" : ""}"><th scope="row"><span class="ai-dot" style="--c:${esc(nation.color || "#888")}"></span>${esc(nationName(slug, maker.nations))}` +
        `<span class="k ai-size">${members.length}/${esc(plan.team_size)}</span></th><td class="ai-players-cell"><div class="ai-players">${names}</div></td>` +
        `<td data-label="Prompt"><ol class="ai-steps">${steps.map((st) => `<li class="${st.tone}">${esc(st.label)}</li>`).join("")}</ol></td>` +
        `<td data-label="Bot"><span class="${bot.tone}">${esc(bot.label)}</span>${row.agent === "missing" && !row.stuck ? '<span class="dim ai-agent">Agent offline</span>' : ""}${resend}</td></tr>`;
    }).join("");
    return `<section class="ai-card"><div class="ai-card-head"><h2>Lobby</h2><span class="k">${plural(joined, "player")} · ${ready} of ${plural(plan.teams.length, "team")} with a ready bot for round ${roundNo}</span></div>
      <p class="k ai-plan-line">${esc(planSummary(plan))}</p>
      <div class="ai-table-wrap"><table class="ai-table"><thead><tr><th>Team</th><th>Players</th><th>Prompt for round ${roundNo}</th><th>Bot</th></tr></thead><tbody>${body}</tbody></table></div></section>`;
  }

  function tablesHtml(id) {
    const state = tournamentState(maker, id);
    const plan = maker.plan;
    if (!plan || plan.id !== id || (state !== "setup" && state !== "running")) return "";
    const tiles = tableTiles(plan.teams, peopleByTeam(), maker.nations, plan.team_size);
    const empty = tiles.filter((t) => t.tone === "empty").length;
    return `<section class="ai-card ai-tables-card"><div class="ai-card-head"><h2>Teams by table</h2>` +
      `<span class="k">${empty ? `<b class="bad">${plural(empty, "empty table")}</b> · ` : ""}live, from who joined · <a href="${ROSTER}" target="_blank" rel="noopener">Room map for the projector</a></span></div>` +
      `<ol class="ai-tables">${tiles.map((t) => `<li class="ai-table-tile is-${t.tone}" style="--c:${esc(t.color)}">` +
        `<span class="ai-table-name">${esc(t.name)}</span><span class="ai-table-count">${esc(t.count)}</span>` +
        `<span class="ai-table-of">${t.tone === "empty" ? "empty table" : t.size ? `of ${esc(t.size)}${t.tone === "full" ? " · full" : ""}` : ""}</span></li>`).join("")}</ol></section>`;
  }

  function roundsHtml() {
    const rounds = (detail && detail.rounds) || [];
    if (!rounds.length) return "";
    const order = ((detail.charts || {}).rounds || rounds.map((r) => r.round));
    const board = detail.leaderboard || [];
    const items = rounds.slice().reverse().map((round) => {
      const index = order.indexOf(round.round);
      const placed = board.map((row) => ({ name: row.name, color: row.color, place: (row.placements || [])[index] }))
        .filter((row) => row.place).sort((a, b) => a.place - b.place);
      return `<li class="ai-round"><div class="ai-round-head"><b>Round ${esc(round.round)}</b>` +
        `<span>${round.winner_name ? `Winner <span class="ai-dot" style="--c:${esc(round.winner_color || "#888")}"></span><b>${esc(round.winner_name)}</b>` : "No winner"}</span>` +
        `<span class="k">${esc(round.how || "")}</span><a href="/rounds/${esc(round.round)}">Round page</a></div>` +
        (placed.length ? `<ol class="ai-places">${placed.map((row) => `<li><span class="ai-dot" style="--c:${esc(row.color || "#888")}"></span>${esc(row.name)}</li>`).join("")}</ol>` : "") + "</li>";
    }).join("");
    return `<section class="ai-card"><div class="ai-card-head"><h2>Rounds played</h2></div><ul class="ai-rounds">${items}</ul></section>`;
  }

  function dashHost() {
    let dash = document.querySelector(".ai-dash");
    if (dash) return dash;
    const main = document.getElementById("t-main");
    if (!main) return null;
    dash = document.createElement("section");
    dash.className = "ai-dash";
    dash.setAttribute("aria-label", "Admin dashboard");
    main.parentNode.insertBefore(dash, main);
    document.body.classList.add("ai-has-dash");
    return dash;
  }

  function fillTournament(slot) {
    if (!maker) return;
    const id = slotTournamentId(slot);
    const bar = barHtml(id);
    if (slot._aiHtml !== bar || !slot.querySelector(".ai-bar")) {
      const focused = slot.contains(document.activeElement) ? document.activeElement.dataset.ai : "";
      slot._aiHtml = bar;
      slot.innerHTML = bar;
      if (focused && slot.querySelector(`[data-ai="${focused}"]`)) slot.querySelector(`[data-ai="${focused}"]`).focus();
    }
    paintCount();
    const dash = dashHost();
    if (!dash) return;
    const html = tablesHtml(id) + lobbyHtml(id) + roundsHtml() || '<section class="ai-card"><p class="k">Nothing to manage here yet.</p></section>';
    if (dash._aiHtml !== html && !dash.contains(document.activeElement)) { dash._aiHtml = html; dash.innerHTML = html; }
  }

  function paintCount() {
    const count = $("ai-count");
    if (!count || !maker) return;
    const t = maker.tournament || {};
    const seconds = t.stage === "match" ? t.match_left_s : t.review_left_s;
    count.textContent = clockText(seconds == null ? null : Number(seconds) - (Date.now() - polledAt) / 1000);
  }

  function fillPeople() {
    const state = tournamentState(maker, pageTournamentId());
    const canMove = state === "setup" || state === "running";
    document.querySelectorAll('li[data-person] [data-admin-slot="person-actions"]').forEach((slot) => {
      if (!canMove) { slot.innerHTML = ""; return; }
      if (slot.querySelector(".ai-person")) return;
      const li = slot.closest("li[data-person]");
      const name = (li.firstChild && li.firstChild.textContent || "").trim();
      slot.innerHTML = `<button type="button" class="ai-person" data-person-id="${esc(li.dataset.person)}" data-person-team="${esc(li.dataset.team)}" ` +
        `data-person-name="${esc(name)}" aria-label="Move or remove ${esc(name)}" title="Move or remove">⋯</button>`;
    });
  }

  function fill() {
    if (!admin) return;
    document.querySelectorAll('[data-admin-slot="tournaments-actions"]').forEach(fillCreate);
    if (!maker) return;
    document.querySelectorAll('[data-admin-slot="tournament-actions"]').forEach(fillTournament);
    fillPeople();
  }

  document.addEventListener("click", (event) => {
    if (!admin) return;
    const target = event.target.closest(".ai-create, [data-ai], .ai-person");
    if (!target || dialog.contains(target)) return;
    if (target.classList.contains("ai-create")) { openCreate(); return; }
    if (target.classList.contains("ai-person")) {
      event.preventDefault(); event.stopPropagation();
      if (maker) openPerson(target.dataset.personId, target.dataset.personTeam, target.dataset.personName);
      return;
    }
    const slot = target.closest('[data-admin-slot="tournament-actions"]');
    const id = slot ? slotTournamentId(slot) : "";
    switch (target.dataset.ai) {
      case "start": startTournament(); break;
      case "edit": openEdit(id); break;
      case "qr": openQr(id || (maker && maker.plan && !maker.plan.hidden_at ? maker.plan.id : "")); break;
      case "pause": action("/api/admin/tournament/pause", "Paused."); break;
      case "resume": action("/api/admin/tournament/resume", "Resumed."); break;
      case "next": startNextRound(target.textContent); break;
      case "end": confirmEnd(); break;
      case "zip": downloadZip(target); break;
      case "archive": confirmArchive(id); break;
      case "resend": resendPrompt(target); break;
    }
  }, true);
  document.addEventListener("arena:rendered", fill);

  // ---- start: check the key once, then fill and keep the controls in step ---------------------------

  (async function init() {
    const who = await call("GET", "/api/admin/whoami");
    if (!who.ok) {
      if (who.status === 403) store.forget();  // a stale or wrong key: this browser is a visitor again
      return;
    }
    admin = true;
    document.body.classList.add("is-admin");
    fill();
    await refresh();
    setInterval(() => { if (!document.hidden && !dialog.open) refresh(); }, 4000);
    setInterval(paintCount, 1000);
  })();
})(typeof window !== "undefined" ? window : globalThis);
