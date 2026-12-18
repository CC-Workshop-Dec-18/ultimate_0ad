/* Admin in place (FLOW-2 "Admin = the same site with admin powers", ~/.cache/arena-work/ADMIN-INPLACE.md).
 * The admin uses the same pages as everyone; in a browser that holds the admin key this script adds the controls
 * into the empty slots the tournament pages carry:
 *   [data-admin-slot="tournaments-actions"]   /tournaments, top right: Create tournament (name + every setting)
 *   [data-admin-slot="tournament-actions"]    a tournament page: Edit (rename any time, settings in Setup), Start,
 *                                             Pause / Resume, End review now, End tournament, the zip, Archive
 *   [data-admin-slot="person-actions"]        each sidebar member (li[data-person][data-team]): move / remove
 * The key: localStorage "arena_admin_key", written when the admin opens /admin/<key> (that page loads this script)
 * or any page with ?key=<admin key> (then stripped from the URL). localStorage is per host, so the key also goes in
 * a cookie for the parent domain (Domain=.gameplan-science.com): a key handed over on admin.gameplan-science.com
 * works on arena.gameplan-science.com too. JS reads it, so it cannot be HttpOnly; the server never reads it. It is checked once (GET /api/admin/whoami); a key
 * the server refuses is forgotten. For everyone else nothing happens: the pages load this script only when a key
 * is in the browser. Every confirm is in the page (a <dialog>), never alert()/confirm().
 * window.ArenaAdmin = {isAdmin(), call(method, path, body)}. The pure parts are exported for node tests. */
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
    const params = new URLSearchParams(search || "");
    return params.get("key") || "";
  }

  /** The cookie Domain shared by the site's hosts: ".gameplan-science.com" for arena./admin.gameplan-science.com;
   * "" (a host-only cookie) for localhost, *.localhost, an IP or a one-label host. Pure. */
  function cookieDomain(hostname) {
    const host = String(hostname || "").toLowerCase().replace(/\.$/, "");
    if (!host || host === "localhost" || host.endsWith(".localhost") || /^[\d.]+$/.test(host) || host.includes(":")) return "";
    const labels = host.split(".");
    return labels.length < 2 ? "" : "." + labels.slice(-2).join(".");
  }

  /** The cookie value for `name` in a document.cookie string, "" if none. Pure. */
  function readCookie(cookies, name) {
    for (const part of String(cookies || "").split(";")) {
      const at = part.indexOf("=");
      if (at > 0 && part.slice(0, at).trim() === name) {
        try { return decodeURIComponent(part.slice(at + 1).trim()); } catch (_) { return ""; }
      }
    }
    return "";
  }

  /** The Set-Cookie string for the key (max_age 0 forgets it). Pure. */
  function keyCookie(value, hostname, isHttps, maxAge) {
    const domain = cookieDomain(hostname);
    return `${STORE}=${encodeURIComponent(value)}; Path=/; Max-Age=${maxAge}; SameSite=Lax` + (domain ? `; Domain=${domain}` : "") + (isHttps ? "; Secure" : "");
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

  /** The buttons a tournament page shows its admin, in order: [{action, label, tone}]. Pure. */
  function tournamentButtons(maker, tournamentId) {
    const t = (maker && maker.tournament) || {};
    const state = tournamentState(maker, tournamentId);
    const edit = { action: "edit", label: state === "setup" ? "Edit" : "Rename", tone: "" };
    if (state === "setup") return [{ action: "start", label: "Start tournament", tone: "acc" }, edit, { action: "qr", label: "Join QR", tone: "" },
      { action: "archive", label: "Archive", tone: "danger" }];
    if (state === "running") {
      const out = [t.is_paused ? { action: "resume", label: "Resume", tone: "acc" } : { action: "pause", label: "Pause", tone: "" }];
      if (t.stage === "review") out.push({ action: "next", label: "End review now", tone: "" });
      return out.concat([edit, { action: "end", label: "End tournament", tone: "danger" }]);
    }
    if (state === "finished") return [{ action: "zip", label: "Download the zip", tone: "" }, edit, { action: "archive", label: "Archive", tone: "danger" }];
    return [edit, { action: "archive", label: "Archive", tone: "danger" }];
  }

  /** The Create / Edit form's values → the JSON body, or the reason it is wrong. Pure. */
  function formBody(values, limits) {
    const l = limits || {};
    const name = String(values.name || "").split(/\s+/).filter(Boolean).join(" ");
    if (!name) return { error: "Give the tournament a name, e.g. “Our First Tournament”." };
    if (name.length > (l.max_name_chars || 80)) return { error: `The name is too long: at most ${l.max_name_chars || 80} characters.` };
    if (values.nameOnly) return { body: { name } };
    const teams = values.teams || [];
    const most = l.max_teams || 8;
    if (teams.length < (l.min_teams || 2) || teams.length > most) return { error: `Pick ${l.min_teams || 2} to ${most} teams.` };
    const fields = [
      ["rounds", "Rounds", 1, l.max_rounds || 30, true],
      ["match_min", "Match minutes", l.min_match_min || 1, l.max_match_min || 60, false],
      ["review_min", "Review minutes", l.min_review_min || 0.5, l.max_review_min || 60, false],
      ["team_size", "Team size", 1, l.max_team_size || 20, true],
    ];
    const body = { name, teams: teams.slice(), empty_slots: values.empty_slots === "sit_out" ? "sit_out" : "starter" };
    for (const [field, label, low, high, whole] of fields) {
      const raw = values[field], n = Number(raw);
      if (raw === "" || raw == null || !Number.isFinite(n) || n < low || n > high) return { error: `${label} must be ${low} to ${high}.` };
      if (whole && !Number.isInteger(n)) return { error: `${label} must be a whole number.` };
      body[field] = n;
    }
    return { body };
  }

  function totalMinutes(rounds, matchMin, reviewMin) {
    const r = Number(rounds), m = Number(matchMin), v = Number(reviewMin);
    if (!(r >= 1) || !(m > 0) || !(v >= 0)) return 0;
    return Math.round(r * m + (r - 1) * v);
  }

  /** One team's bot for the coming round: {tone, label}. Pure. */
  function botStatus(row, members, emptySlots, roundNo) {
    const status = row && row.status;
    if (status === "ready") return { tone: "good", label: "bot ready" };
    if (status === "failed") return { tone: "bad", label: Number(roundNo) > 1 ? "bot failed: its last bot plays" : "bot failed: starter bot plays" };
    if (BUILDING.has(status)) return { tone: "warn", label: status === "queued" ? "prompt in, waiting" : `prompt in, bot ${status}` };
    if (!members) return { tone: "dim", label: emptySlots === "sit_out" ? "nobody: sits out" : "nobody: starter bot" };
    return { tone: "dim", label: Number(roundNo) > 1 ? "no prompt: its last bot plays" : "no prompt yet" };
  }

  /** Before Start (warn, never block): the teams without a ready bot. Pure. */
  function startWarnings(planTeams, peopleByTeam, rows, emptySlots, nations) {
    const byTeam = {};
    (rows || []).forEach((row) => { byTeam[row.team] = row; });
    const warnings = [];
    for (const slug of planTeams || []) {
      const members = (peopleByTeam[slug] || []).length;
      const status = (byTeam[slug] || {}).status;
      if (status === "ready") continue;
      const name = nationName(slug, nations);
      if (!members) warnings.push(emptySlots === "sit_out" ? `${name}: nobody joined, it sits out.` : `${name}: nobody joined, the starter bot plays.`);
      else if (BUILDING.has(status)) warnings.push(`${name}: its bot is still being written; the starter bot plays if it is not ready in time.`);
      else if (status === "failed") warnings.push(`${name}: its bot failed the checks; the starter bot plays.`);
      else warnings.push(`${name}: no prompt yet; the starter bot plays.`);
    }
    return warnings;
  }

  const api = { keyFromUrl, searchWithoutKey, cookieDomain, readCookie, keyCookie, tournamentState, tournamentButtons, formBody, totalMinutes, botStatus, startWarnings, plural, nationName };
  if (typeof module === "object" && module.exports) module.exports = api;
  if (typeof document === "undefined") return;

  // ---- the key -------------------------------------------------------------------------------------

  const g = root;
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const COOKIE_AGE_S = 30 * 24 * 3600;
  const https = location.protocol === "https:";
  const store = {
    get() {
      let local = "";
      try { local = localStorage.getItem(STORE) || ""; } catch (_) { /* private mode */ }
      return local || readCookie(document.cookie, STORE);
    },
    set(value) {
      try { localStorage.setItem(STORE, value); } catch (_) { /* private mode */ }
      document.cookie = keyCookie(value, location.hostname, https, COOKIE_AGE_S);
    },
    forget() {
      try { localStorage.removeItem(STORE); } catch (_) { /* private mode */ }
      document.cookie = keyCookie("", location.hostname, https, 0);
    },
  };
  const handed = keyFromUrl(location.pathname, location.search);
  if (handed) store.set(handed);
  else if (store.get()) store.set(store.get());  // an older hand-over (localStorage only) reaches the other hosts too
  if (!location.pathname.startsWith("/admin/") && /[?&]key=/.test(location.search)) {
    try { history.replaceState(history.state, "", location.pathname + searchWithoutKey(location.search) + location.hash); } catch (_) { /* old browser */ }
  }
  let admin = false;

  async function call(method, path, body) {
    const key = store.get();
    if (!key) return { ok: false, status: 403, error: "no admin key in this browser" };
    try {
      const r = await fetch(path, { method, cache: "no-store", headers: { "Authorization": "Bearer " + key, "Content-Type": "application/json" },
        body: body === undefined ? undefined : JSON.stringify(body) });
      const d = await r.json().catch(() => ({}));
      return { ...d, ok: r.ok && d.ok !== false, status: r.status };
    } catch (_) {
      return { ok: false, status: 0, error: "the web server did not answer: try again" };
    }
  }

  g.ArenaAdmin = { isAdmin: () => admin, call };
  if (!store.get() || location.pathname.startsWith("/admin/")) return;  // the /admin page only hands the key over

  // ---- state ---------------------------------------------------------------------------------------

  let maker = null, teams = null, generations = null;
  let toastTimer = 0;

  async function refresh() {
    const wantLobby = !!document.querySelector('[data-admin-slot="tournament-actions"]');
    const [m, t, gens] = await Promise.all([
      call("GET", "/api/admin/tournament/maker"),
      wantLobby ? call("GET", "/api/admin/teams") : Promise.resolve(null),
      wantLobby ? call("GET", "/api/admin/generations") : Promise.resolve(null)]);
    if (m.ok !== false && m.tournament) maker = m;
    if (t && t.teams) teams = t;
    if (gens && gens.teams) generations = gens;
    fill();
  }

  function peopleByTeam() {
    const out = {};
    for (const team of (teams && teams.teams) || []) out[team.slug] = team.people || [];
    return out;
  }

  function slotTournamentId(slot) {
    return (slot && slot.dataset.tournament) || ((maker && maker.tournament) || {}).id || "";
  }

  function pageTournamentId() {
    const slot = document.querySelector('[data-admin-slot="tournament-actions"]');
    if (slot) return slotTournamentId(slot);
    const match = location.pathname.match(/^\/tournaments\/([^/]+)/);
    return match ? decodeURIComponent(match[1]) : ((maker && maker.tournament) || {}).id || "";
  }

  // ---- shared UI: a dialog, a toast ----------------------------------------------------------------

  const dialog = document.createElement("dialog");
  dialog.className = "ai-dialog";
  dialog.setAttribute("aria-labelledby", "ai-dialog-title");
  dialog.innerHTML = `<form method="dialog" id="ai-dialog-form"><h2 id="ai-dialog-title"></h2><div id="ai-dialog-body"></div>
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

  function say(text, tone) {
    toast.textContent = text;
    toast.className = "ai-toast show " + (tone || "");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { toast.className = "ai-toast"; }, tone === "bad" ? 7000 : 3500);
  }

  /** Open the in-page dialog. `onOk` returns an error text to keep it open, or "" to close it. */
  function openDialog(title, bodyHtml, okText, onOk, danger) {
    $("ai-dialog-title").textContent = title;
    $("ai-dialog-body").innerHTML = bodyHtml;
    $("ai-dialog-error").textContent = "";
    $("ai-dialog-ok").textContent = okText;
    $("ai-dialog-ok").hidden = !okText;
    $("ai-dialog-ok").className = "btn " + (danger ? "danger" : "acc");
    dialogSubmit = onOk;
    if (!dialog.open) dialog.showModal();
    const first = dialog.querySelector("input:not([disabled]), select, #ai-dialog-cancel");
    if (first) first.focus();
  }

  $("ai-dialog-cancel").addEventListener("click", () => dialog.close());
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
  dialog.addEventListener("click", (event) => {
    const first = event.target.closest("[data-first]");
    if (!first) return;
    const n = Number(first.dataset.first);
    dialog.querySelectorAll("#ai-nations input").forEach((input, i) => { input.checked = i < n; });
    paintTotal();
  });

  // ---- the Create / Edit form ----------------------------------------------------------------------

  function formHtml(values, settingsLocked) {
    const nations = (maker && maker.nations) || [];
    const picked = new Set(values.teams || []);
    const l = (maker && maker.limits) || {};
    const lock = settingsLocked ? " disabled" : "";
    const firsts = [2, 4, 6, 8].filter((n) => n <= nations.length).map((n) => `<button type="button" class="btn ai-first" data-first="${n}">${n}</button>`).join("");
    return `<label class="ai-name">Name <input id="ai-name" type="text" maxlength="${l.max_name_chars || 80}" required
        placeholder="Our First Tournament" autocomplete="off" value="${esc(values.name || "")}"></label>
      ${settingsLocked ? '<p class="k">The settings are fixed once the tournament has started: only the name can change.</p>' : ""}
      <fieldset class="ai-nations"${lock}><legend>Teams <span class="k" id="ai-team-count"></span> <span class="ai-firsts">First ${firsts}</span></legend>
        <div id="ai-nations">${nations.map((n) => `<label class="ai-nation" style="--c:${esc(n.color || "#888")}"><input type="checkbox" value="${esc(n.slug)}"${picked.has(n.slug) ? " checked" : ""}>` +
          `<span class="sw"></span>${esc(n.name)}</label>`).join("")}</div></fieldset>
      <fieldset class="ai-numbers"${lock}>
        <label>Rounds <input id="ai-rounds" type="number" min="1" max="${l.max_rounds || 30}" step="1" inputmode="numeric" value="${esc(values.rounds)}"></label>
        <label>Match minutes <input id="ai-match" type="number" min="1" max="${l.max_match_min || 60}" step="0.5" inputmode="decimal" value="${esc(values.match_min)}"></label>
        <label>Review minutes <input id="ai-review" type="number" min="0.5" max="${l.max_review_min || 60}" step="0.5" inputmode="decimal" value="${esc(values.review_min)}"></label>
        <label>Team size max <input id="ai-size" type="number" min="1" max="${l.max_team_size || 20}" step="1" inputmode="numeric" value="${esc(values.team_size)}"></label>
      </fieldset>
      <fieldset class="ai-empty"${lock}><legend>Teams with no prompt</legend>
        <label><input type="radio" name="ai-empty" value="starter"${values.empty_slots !== "sit_out" ? " checked" : ""}> Starter bot plays</label>
        <label><input type="radio" name="ai-empty" value="sit_out"${values.empty_slots === "sit_out" ? " checked" : ""}> Sit out</label>
      </fieldset>
      <p class="k" id="ai-total"></p>`;
  }

  function formValues(nameOnly) {
    return {
      nameOnly, name: $("ai-name").value,
      teams: Array.from(dialog.querySelectorAll("#ai-nations input:checked")).map((input) => input.value),
      rounds: $("ai-rounds").value, match_min: $("ai-match").value, review_min: $("ai-review").value, team_size: $("ai-size").value,
      empty_slots: (dialog.querySelector('input[name="ai-empty"]:checked') || {}).value,
    };
  }

  function paintTotal() {
    if (!$("ai-rounds")) return;
    const v = formValues(false);
    $("ai-team-count").textContent = `· ${v.teams.length} picked`;
    const total = totalMinutes(v.rounds, v.match_min, v.review_min);
    $("ai-total").textContent = total ? `About ${total} minutes in all: ${plural(Number(v.rounds), "match")} and a review after each but the last.` : "";
  }

  function createDefaults() {
    const d = (maker && maker.defaults) || {};
    return { name: "", teams: ((maker && maker.nations) || []).map((n) => n.slug), rounds: 5, match_min: d.match_min || 5,
             review_min: d.review_min || 5, team_size: 5, empty_slots: d.empty_slots || "starter" };
  }

  async function openCreate() {
    await refresh();
    if (!maker) { say("The admin data did not load: try again.", "bad"); return; }
    const t = maker.tournament || {};
    const current = tournamentState(maker, t.id);
    if (current === "running") {
      openDialog("Create a tournament", `<p><b>End the running tournament first.</b></p><p>${esc(t.name || t.id)} is on round ${esc(t.round)} of ${esc(t.rounds_total)}.</p>`,
        "End tournament", () => endTournament(), true);
      return;
    }
    if (current === "setup") {
      const plan = maker.plan;
      // One tournament at a time: replacing the one in Setup archives it (never deleted; a started one is never touched).
      openDialog("Create a tournament", `<p>There's a tournament that hasn't started yet: <b>${esc(plan.name || plan.id)}</b>. Remove it and make a new one?</p>` +
        `<p class="k">It leaves the list with its people and prompts; nothing is deleted.</p>`, "Remove and create new", async () => {
        const d = await call("POST", `/api/admin/tournaments/${encodeURIComponent(plan.id)}/archive`);
        if (!d.ok) return d.error || "Not removed.";
        await refresh();
        openCreateForm();
        return "";
      }, true);
      return;
    }
    openCreateForm();
  }

  function openCreateForm() {
    openDialog("Create a tournament", formHtml(createDefaults(), false), "Create tournament", async () => {
      const parsed = formBody(formValues(false), maker.limits);
      if (parsed.error) return parsed.error;
      const d = await call("POST", "/api/admin/tournament/new", parsed.body);
      if (!d.ok) return d.error || "Not created.";
      location.href = `/tournaments/${encodeURIComponent(d.plan.id)}`;
      return "";
    });
    paintTotal();
  }

  async function openEdit(tournamentId) {
    const state = tournamentState(maker, tournamentId);
    const plan = state === "setup" || (maker.plan && maker.plan.id === tournamentId) ? maker.plan : null;
    const heading = document.querySelector(".t-head h1, .t-title, h1");
    const nameNow = (plan && plan.name) || (state !== "other" && maker.tournament.name) || (heading ? heading.textContent.trim() : "");
    const values = plan ? { ...plan, name: nameNow } : { ...createDefaults(), name: nameNow };
    const nameOnly = state !== "setup";
    openDialog(nameOnly ? "Rename the tournament" : "Edit the tournament", formHtml(values, nameOnly), nameOnly ? "Rename" : "Save", async () => {
      const parsed = formBody(formValues(nameOnly), maker.limits);
      if (parsed.error) return parsed.error;
      const d = await call("PATCH", `/api/admin/tournaments/${encodeURIComponent(tournamentId)}`, parsed.body);
      if (!d.ok) return d.error || "Not saved.";
      say(nameOnly ? "Renamed." : "Settings saved.", "good");
      setTimeout(() => location.reload(), 400);  // the page shows the new name and settings
      return "";
    });
    if (nameOnly) dialog.querySelectorAll("fieldset").forEach((set) => { set.hidden = true; });
    paintTotal();
  }

  // ---- actions -------------------------------------------------------------------------------------

  async function action(name, path, done) {
    const d = await call("POST", path);
    say(d.ok ? done : d.error || "That did not work.", d.ok ? "good" : "bad");
    await refresh();
    return d.ok ? "" : d.error || "That did not work.";
  }

  async function endTournament() {
    const error = await action("end", "/api/admin/tournament/end", "The tournament has ended.");
    if (!error) setTimeout(() => location.reload(), 600);
    return error;
  }

  function startTournament() {
    const plan = maker.plan;
    const warnings = startWarnings(plan.teams, peopleByTeam(), (generations && generations.teams) || [], plan.empty_slots, maker.nations);
    const body = `<p><b>${esc(plan.name || plan.id)}</b>: ${plural(plan.teams.length, "team")}, ${plural(plan.rounds, "round")} of ${esc(plan.match_min)} min + ${esc(plan.review_min)} min review. Round 1 starts now.</p>` +
      (warnings.length ? `<p class="ai-warn-title">Not every team has a ready bot (you can still start):</p><ul class="ai-warn">${warnings.map((w) => `<li>${esc(w)}</li>`).join("")}</ul>` : "<p>Every team has a ready bot.</p>");
    openDialog("Start the tournament?", body, "Start tournament", async () => {
      const error = await action("start", "/api/admin/tournament/start", "Round 1 is starting.");
      if (!error) setTimeout(() => location.reload(), 600);
      return error;
    });
  }

  function confirmEnd() {
    const t = maker.tournament || {};
    openDialog("End the tournament?", `<p>${esc(t.name || t.id)} ends now, after round ${esc(t.round)}.` +
      (t.stage === "match" ? " The match playing ends too and counts as it stands." : "") + " This cannot be undone.</p>", "End tournament", endTournament, true);
  }

  function confirmArchive(tournamentId) {
    const setup = tournamentState(maker, tournamentId) === "setup";
    openDialog("Archive this tournament?", `<p>It leaves the Tournaments list. Nothing is deleted: its results stay, and a direct link still opens it.` +
      (setup ? " It is still in Setup: the people who joined it lose it, and it can no longer start." : "") + "</p>", "Archive", async () => {
      const d = await call("POST", `/api/admin/tournaments/${encodeURIComponent(tournamentId)}/archive`);
      if (!d.ok) return d.error || "Not archived.";
      location.href = "/tournaments";
      return "";
    }, true);
  }

  async function downloadZip(button) {
    button.disabled = true;
    say("Making the zip: this takes a few seconds…");
    try {
      const r = await fetch("/api/admin/tournament/archive.zip", { headers: { "Authorization": "Bearer " + store.get() }, cache: "no-store" });
      if (!r.ok) { const d = await r.json().catch(() => ({})); say(d.error || "No zip.", "bad"); return; }
      const link = document.createElement("a");
      link.href = URL.createObjectURL(await r.blob());
      link.download = `arena-${(maker.tournament || {}).id || "tournament"}.zip`;
      document.body.appendChild(link); link.click(); link.remove();
      setTimeout(() => URL.revokeObjectURL(link.href), 10000);
      say("Zip downloaded.", "good");
    } catch (_) { say("The zip did not download: try again.", "bad"); } finally { button.disabled = false; }
  }

  function showQr(tournamentId) {
    const url = `${location.origin}/tournaments/${encodeURIComponent(tournamentId)}`;
    openDialog("Join this tournament", `<div class="ai-qr"><img alt="QR code to the tournament page" src="/api/qr?data=${encodeURIComponent(url)}"><p>${esc(url.replace(/^https?:\/\//, ""))}</p></div>`, "", null);
  }

  // ---- people (the sidebar's members) ---------------------------------------------------------------

  function personTeams() {
    const id = pageTournamentId();
    if (maker && maker.plan && maker.plan.id === id) return maker.plan.teams;
    return Array.from(new Set(Array.from(document.querySelectorAll("li[data-team]")).map((li) => li.dataset.team)));
  }

  function openPerson(li) {
    const name = (li.firstChild && li.firstChild.textContent || li.textContent || "").trim();
    const team = li.dataset.team, personId = li.dataset.person;
    const options = personTeams().filter((slug) => slug !== team)
      .map((slug) => `<option value="${esc(slug)}">${esc(nationName(slug, maker && maker.nations))}</option>`).join("");
    openDialog(name, `<p class="k">On ${esc(nationName(team, maker && maker.nations))}.</p>
      <label class="ai-move">Move to <select id="ai-move-team"><option value="">another team…</option>${options}</select></label>
      <p><button type="button" class="btn danger" id="ai-remove">Remove ${esc(name)} from the team</button></p>`, "Move", async () => {
      const target = $("ai-move-team").value;
      if (!target) return "Pick a team to move to (or Remove).";
      const d = await call("POST", `/api/admin/people/${encodeURIComponent(personId)}/move`, { team: target });
      if (!d.ok) return d.error || "Not moved.";
      say(d.text || "Moved.", "good");
      return "";
    });
    $("ai-remove").addEventListener("click", () => {
      openDialog(`Remove ${name}?`, `<p>${esc(name)} leaves ${esc(nationName(team, maker && maker.nations))}. They can join again with their name.</p>`, "Remove", async () => {
        const d = await call("DELETE", `/api/admin/people/${encodeURIComponent(personId)}`);
        if (!d.ok) return d.error || "Not removed.";
        say(d.text || "Removed.", "good");
        return "";
      }, true);
    });
  }

  // ---- filling the slots ---------------------------------------------------------------------------

  function fillCreate(slot) {
    if (slot.querySelector(".ai-create")) return;
    slot.innerHTML = `<button type="button" class="btn acc ai-create">Create tournament</button>`;
  }

  function lobbyLine(plan) {
    const people = peopleByTeam(), rows = {};
    for (const row of (generations && generations.teams) || []) rows[row.team] = row;
    const roundNo = (generations && generations.round) || 1;
    const joined = plan.teams.reduce((sum, slug) => sum + (people[slug] || []).length, 0);
    const ready = plan.teams.filter((slug) => (rows[slug] || {}).status === "ready").length;
    const chips = plan.teams.map((slug) => {
      const status = botStatus(rows[slug], (people[slug] || []).length, plan.empty_slots, roundNo);
      return `<li class="ai-chip ${status.tone}"><b>${esc(nationName(slug, maker.nations))}</b> ${esc(status.label)}</li>`;
    }).join("");
    return `<p class="ai-summary">${plural(joined, "person")} joined · ${ready} of ${plural(plan.teams.length, "team")} with a ready bot for round ${roundNo}</p><ul class="ai-chips">${chips}</ul>`;
  }

  function fillTournament(slot) {
    if (!maker) return;
    const id = slotTournamentId(slot);
    const state = tournamentState(maker, id);
    const buttons = tournamentButtons(maker, id).map((b) =>
      `<button type="button" class="btn ${esc(b.tone)}" data-ai="${esc(b.action)}">${esc(b.label)}</button>`).join("");
    const label = { setup: "Admin · Setup", running: "Admin · Running", finished: "Admin · Finished", other: "Admin" }[state];
    const extra = state === "setup" ? lobbyLine(maker.plan) : state === "running" ? lobbyLine(maker.plan || { teams: [], empty_slots: "starter" }) : "";
    const html = `<div class="ai-bar"><span class="ai-tag">${esc(label)}</span><div class="ai-buttons">${buttons}</div></div>${extra}`;
    if (slot._aiHtml === html && slot.querySelector(".ai-bar")) return;
    const focused = slot.contains(document.activeElement) ? document.activeElement.dataset.ai : "";
    slot._aiHtml = html;
    slot.innerHTML = html;
    if (focused && slot.querySelector(`[data-ai="${focused}"]`)) slot.querySelector(`[data-ai="${focused}"]`).focus();
  }

  function fillPeople() {
    const id = pageTournamentId();
    const state = tournamentState(maker, id);
    const canMove = state === "setup" || state === "running";
    document.querySelectorAll('li[data-person] [data-admin-slot="person-actions"]').forEach((slot) => {
      if (!canMove) { slot.innerHTML = ""; return; }
      if (slot.querySelector(".ai-person")) return;
      const li = slot.closest("li[data-person]");
      const name = (li.firstChild && li.firstChild.textContent || "").trim();
      slot.innerHTML = `<button type="button" class="ai-person" aria-label="Move or remove ${esc(name)}" title="Move or remove">⋯</button>`;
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
      if (maker) openPerson(target.closest("li[data-person]"));
      return;
    }
    const slot = target.closest('[data-admin-slot="tournament-actions"]');
    const id = slotTournamentId(slot);
    switch (target.dataset.ai) {
      case "start": startTournament(); break;
      case "edit": openEdit(id); break;
      case "qr": showQr(id); break;
      case "pause": action("pause", "/api/admin/tournament/pause", "Paused."); break;
      case "resume": action("resume", "/api/admin/tournament/resume", "Resumed."); break;
      case "next": action("next", "/api/admin/tournament/next", "The next match is starting."); break;
      case "end": confirmEnd(); break;
      case "zip": downloadZip(target); break;
      case "archive": confirmArchive(id); break;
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
  })();
})(typeof window !== "undefined" ? window : globalThis);
