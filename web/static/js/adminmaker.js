/* Admin page: the tournament maker (docs/TOURNAMENT.md). The workflow as steps, Set up → Open doors →
 * Join → Prompts → Start → Rounds → Finished → Archive → Clear, with the current one lit and only the
 * buttons it allows; the New tournament form; Clear teams; the archive zip and the git branch per round;
 * and which team's bot is ready for the next round. Reads GET /api/admin/tournament/maker (the rules
 * live in web/tournament_plan.py) and the engineers' statuses (adminengineers.js sends them). */
(function () {
  const STATUS = {
    ready: ["Ready", "good"], writing: ["Writing", "busy"], checking: ["Checking", "busy"], queued: ["Queued", "busy"],
    failed: ["Failed", "bad"], waiting: ["No prompt yet", "idle"],
  };
  const nationName = (slug) => String(slug || "").replace(/^./, (c) => c.toUpperCase());
  const PLURALS = { person: "people", match: "matches" };
  const plural = (n, word) => `${n} ${n === 1 ? word : PLURALS[word] || word + "s"}`;
  const minutes = (m) => (Number(m) % 1 ? Number(m).toFixed(1).replace(/\.0$/, "") : String(Number(m)));

  /** The four buttons: which show, which work now, and why not. Only what `actions` allows shows. Pure. */
  function makerButtons(maker) {
    const actions = new Set(((maker || {}).workflow || {}).actions || []);
    const tournament = (maker || {}).tournament || {};
    const revealed = Number(tournament.revealed_through || 0);
    const people = Number((maker || {}).people || 0);
    return {
      new: { shown: actions.has("new"), enabled: actions.has("new") },
      start: { shown: actions.has("start"), enabled: actions.has("start") },
      archive: { shown: actions.has("archive"), enabled: actions.has("archive") && revealed > 0,
        why: revealed > 0 ? "" : "nothing to archive until round 1 ends" },
      clear: { shown: actions.has("clear"), enabled: actions.has("clear") && people > 0,
        why: people > 0 ? "" : "the teams are empty" },
    };
  }

  /** What to do on the current step, in one or two plain sentences with the counts. Pure. */
  function stepNote(maker) {
    const m = maker || {};
    const current = (m.workflow || {}).current || "setup";
    const plan = m.plan || {};
    const t = m.tournament || {};
    const teams = (plan.teams || []).length;
    const ready = Number(m.teams_ready || 0), withPeople = Number(m.teams_with_people || 0), prompted = Number(m.teams_prompted || 0);
    const people = Number(m.people || 0);
    switch (current) {
      case "setup":
        return plan.cleared_at ? "The teams are empty. Set up the next tournament with the form below."
          : "Pick the teams, rounds and times below, then press Set up tournament.";
      case "doors":
        return `Tournament set up for ${plural(teams, "team")}. Put the Join QR code on the projector; nobody has joined yet.`;
      case "join":
        return `${plural(people, "person")} joined, on ${withPeople} of ${teams} teams. Waiting for the first round 1 prompt.`;
      case "prompts":
        return `${ready} of ${withPeople} teams with people have a bot ready for round 1 (${prompted} sent a prompt). ` +
          "You can start now: a team without a bot plays the house bot.";
      case "start":
        return `Every team with people has a bot ready (${ready} of ${withPeople}). Press Start tournament.`;
      case "rounds":
        return `Round ${t.round || 0} of ${t.rounds_total || plan.rounds || "?"}: ${t.stage === "review" ? "review" : "match"}` +
          `${t.is_paused ? " (paused)" : ""}. Pause, extend or end it on the Tournament card below.`;
      case "finished":
        return "The tournament is over. Download the archive, then clear the teams for the next group.";
      case "clear":
        return "Archived. Clear the teams for the next group, or set up a new tournament straight away.";
      default:
        return "";
    }
  }

  /** One chip per team in the plan: is its bot ready for the next match? Pure. */
  function readiness(planTeams, generationTeams, emptySlots, roundNo) {
    const bySlug = new Map((generationTeams || []).map((row) => [row.team, row]));
    return (planTeams || []).map((slug) => {
      const row = bySlug.get(slug) || {};
      const [label, tone] = STATUS[row.status] || STATUS.waiting;
      // Round 1: nothing played yet, so the house bot (or nobody). Later: the team's last bot plays again.
      const fallback = Number(roundNo) > 1 ? "its last bot plays again" : emptySlots === "sit_out" ? "sits out if empty" : "house bot plays";
      return { team: slug, name: nationName(slug), label, tone, by: row.by || "",
        detail: row.status === "failed" ? (row.reason || "the last good bot plays") : row.status === "waiting" || !row.status ? fallback : row.by ? "by " + row.by : "" };
    });
  }

  /** The form's values → the JSON body for POST /api/admin/tournament/new, or the reason it is wrong. Pure. */
  function formBody(values, limits) {
    const l = limits || {};
    const name = String(values.name || "").split(/\s+/).filter(Boolean).join(" ");
    if (!name) return { error: "Give the tournament a name, e.g. “Our First Tournament”." };
    const teams = (values.teams || []).slice();
    if (teams.length < (l.min_teams || 2) || teams.length > (l.max_teams || 8)) return { error: `Pick ${l.min_teams || 2} to ${l.max_teams || 8} teams.` };
    const body = { name, teams, rounds: Number(values.rounds), match_min: Number(values.match_min), review_min: Number(values.review_min),
      empty_slots: values.empty_slots === "sit_out" ? "sit_out" : "starter", team_size: Number(values.team_size) };
    const bad = [["rounds", "Rounds", 1, l.max_rounds || 30, true], ["match_min", "Match minutes", l.min_match_min || 1, l.max_match_min || 60, false],
      ["review_min", "Review minutes", l.min_review_min || 0.5, l.max_review_min || 60, false], ["team_size", "Team size", 1, l.max_team_size || 20, true]]
      .find(([k, , low, high, whole]) => !Number.isFinite(body[k]) || body[k] < low || body[k] > high || (whole && body[k] !== Math.round(body[k])));
    if (bad) return { error: `${bad[1]} must be ${bad[4] ? "a whole number " : ""}from ${bad[2]} to ${bad[3]}.` };
    return { body };
  }

  /** "about 20 min": every match and every review but the last one. Pure. */
  function totalMinutes(rounds, matchMin, reviewMin) {
    const total = Number(rounds) * Number(matchMin) + Math.max(0, Number(rounds) - 1) * Number(reviewMin);
    return Number.isFinite(total) && total > 0 ? Math.round(total) : null;
  }

  if (typeof module === "object" && module.exports) {
    module.exports = { makerButtons, stepNote, readiness, formBody, totalMinutes, plural };
    return;
  }
  const box = document.getElementById("maker");
  if (!box) return;
  const key = () => window.ARENA_KEY || "";
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const $m = (id) => document.getElementById(id);
  let maker = null, generations = null, formOpen = null, formFilledFor = null, lastStep = null;

  box.innerHTML = `
    <h2>Tournament maker <span class="secondary" id="mk-plan"></span></h2>
    <ol class="mk-steps" id="mk-steps" aria-label="The organiser's steps"></ol>
    <p class="mk-now" id="mk-now" role="status" aria-live="polite"></p>
    <div class="btnrow big mk-actions">
      <button type="button" id="mk-new" aria-expanded="false" aria-controls="mk-form">New tournament</button>
      <button type="button" id="mk-qr">Show the Join QR</button>
      <button type="button" id="mk-start" class="acc">Start tournament</button>
      <button type="button" id="mk-archive">Download the archive</button>
      <button type="button" id="mk-clear" class="danger">Clear teams</button>
    </div>
    <p class="mk-msg" id="mk-msg" role="alert"></p>
    <form id="mk-form" class="mk-form" hidden>
      <fieldset id="mk-fields">
        <legend class="mk-legend">New tournament</legend>
        <label class="mk-field"><span class="mk-label">Name</span> <input id="mk-name" type="text" maxlength="80" placeholder="Our First Tournament" autocomplete="off"></label>
        <div class="mk-field">
          <span class="mk-label">Teams <span class="k" id="mk-team-count"></span></span>
          <div class="mk-nations" id="mk-nations"></div>
          <div class="mk-quick k">First <span id="mk-firsts"></span></div>
        </div>
        <div class="mk-grid">
          <label class="mk-field"><span class="mk-label">Rounds</span><input id="mk-rounds" type="number" min="1" step="1" inputmode="numeric" required></label>
          <label class="mk-field"><span class="mk-label">Match minutes</span><input id="mk-match" type="number" min="1" step="0.5" inputmode="decimal" required></label>
          <label class="mk-field"><span class="mk-label">Review minutes</span><input id="mk-review" type="number" min="0.5" step="0.5" inputmode="decimal" required></label>
          <label class="mk-field"><span class="mk-label">People per team</span><input id="mk-size" type="number" min="1" step="1" inputmode="numeric" required></label>
        </div>
        <div class="mk-field">
          <span class="mk-label">A team nobody joined</span>
          <div class="mk-radios">
            <label><input type="radio" name="mk-empty" value="starter"> a house bot plays it</label>
            <label><input type="radio" name="mk-empty" value="sit_out"> it sits out</label>
          </div>
        </div>
        <p class="k" id="mk-total"></p>
        <div class="btnrow big"><button type="submit" class="acc" id="mk-submit">Set up tournament</button>
          <button type="button" id="mk-cancel">Cancel</button></div>
        <p class="k" id="mk-locked" hidden>Locked while a tournament runs: end it on the Tournament card first.</p>
      </fieldset>
    </form>
    <div class="mk-ready" id="mk-ready-wrap" hidden>
      <h3 class="mk-sub">Bots for round <span id="mk-ready-round"></span> <span class="k" id="mk-ready-count"></span></h3>
      <ul class="mk-chips" id="mk-ready"></ul>
    </div>
    <div class="mk-git" id="mk-git-wrap" hidden>
      <h3 class="mk-sub">Git, one branch per round</h3>
      <ul class="mk-git-list" id="mk-git"></ul>
    </div>
    <div class="mk-overlay" id="mk-overlay" hidden>
      <div class="mk-overlay-card" role="dialog" aria-modal="true" aria-label="Join QR code">
        <img id="mk-overlay-img" alt="QR code for the Join page">
        <p class="mk-overlay-url" id="mk-overlay-url"></p>
        <p class="k">Scan to join a team. Press Esc or tap to close.</p>
      </div>
    </div>`;

  function say(text, isBad) {
    const line = $m("mk-msg");
    line.className = "mk-msg " + (isBad ? "bad" : "ok");
    line.textContent = text || "";
    clearTimeout(say._t);
    if (text && !isBad) say._t = setTimeout(() => { line.textContent = ""; }, 8000);
    const toast = $m("toast");
    if (toast && text) {
      toast.textContent = (isBad ? "FAILED: " : "") + text;
      toast.style.display = "block";
      clearTimeout(say._toast);
      say._toast = setTimeout(() => { toast.style.display = "none"; }, 2600);
    }
  }

  async function call(method, path, body) {
    try {
      const r = await fetch(path, { method, cache: "no-store", headers: { "Authorization": "Bearer " + key(), "Content-Type": "application/json" },
        body: body === undefined ? undefined : JSON.stringify(body) });
      const d = await r.json().catch(() => ({}));
      return { ...d, ok: r.ok && d.ok !== false, status: r.status };
    } catch (e) {
      return { ok: false, error: "web server unreachable" };
    }
  }

  // ---- painting ----------------------------------------------------------------------------

  function paintPlan() {
    const plan = maker.plan;
    const t = maker.tournament || {};
    $m("mk-plan").textContent = !plan ? (t.id ? `· ${t.id} (started from the server defaults, not a plan)` : "· no tournament set up yet")
      : `· ${plan.id} · ${plan.teams.map(nationName).join(", ")} · ${plural(plan.rounds, "round")} of ${minutes(plan.match_min)} + ${minutes(plan.review_min)} min`;
  }

  function paintSteps() {
    const steps = (maker.workflow || {}).steps || [];
    const html = steps.map((step, i) => {
      const mark = step.state === "done" ? "✓" : String(i + 1);
      return `<li class="mk-step ${esc(step.state)}"${step.state === "current" ? ' aria-current="step"' : ""} title="${esc(step.hint)}">` +
        `<span class="mk-dot" aria-hidden="true">${mark}</span><span class="mk-step-label">${esc(step.label)}</span></li>`;
    }).join("");
    if ($m("mk-steps")._html !== html) { $m("mk-steps")._html = html; $m("mk-steps").innerHTML = html; }
    $m("mk-now").innerHTML = `<b>${esc((steps.find((s) => s.state === "current") || {}).label || "")}</b> ${esc(stepNote(maker))}`;
  }

  function paintButtons() {
    const buttons = makerButtons(maker);
    const current = (maker.workflow || {}).current;
    for (const [name, id] of [["new", "mk-new"], ["start", "mk-start"], ["archive", "mk-archive"], ["clear", "mk-clear"]]) {
      const button = $m(id), state = buttons[name];
      button.hidden = !state.shown;
      button.disabled = !state.enabled || button.dataset.busy === "1";
      button.title = state.why || "";
    }
    $m("mk-qr").hidden = !["doors", "join", "prompts", "start"].includes(current);
    $m("mk-qr").classList.toggle("acc", current === "doors");
    $m("mk-new").classList.toggle("acc", current === "setup" || current === "clear");
    $m("mk-archive").classList.toggle("acc", current === "finished");  // the one thing to do next
    $m("mk-clear").textContent = maker.people ? `Clear teams (${plural(maker.people, "person")})` : "Clear teams";
  }

  function paintForm() {
    const buttons = makerButtons(maker);
    const current = (maker.workflow || {}).current;
    // Open by itself on Set up (once per step), never closed under the organiser's hands.
    if (current !== lastStep) {
      if (current === "setup") formOpen = true;
      else if (current === "rounds") formOpen = false;
      lastStep = current;
    }
    const open = !!formOpen && buttons.new.shown;
    $m("mk-form").hidden = !open;
    $m("mk-new").setAttribute("aria-expanded", String(open));
    $m("mk-fields").disabled = !buttons.new.enabled;
    $m("mk-locked").hidden = buttons.new.enabled;
    $m("mk-cancel").hidden = current === "setup";  // on Set up the form is the task itself
    const fresh = maker.plan && !maker.plan.started_at && current !== "setup";
    $m("mk-submit").textContent = fresh ? "Replace the plan" : "Set up tournament";
    // Fill the form from the defaults (the last plan, else the env) once per plan, not on every poll.
    const filledFor = (maker.plan && maker.plan.id) || "none";
    if (formFilledFor !== filledFor && !box.contains(document.activeElement)) {
      formFilledFor = filledFor;
      fillForm(maker.defaults || {});
    }
    paintTotal();
  }

  function fillForm(defaults) {
    $m("mk-name").value = (maker.plan && !maker.plan.started_at && maker.plan.name) || "";
    const chosen = new Set(defaults.teams || []);
    $m("mk-nations").innerHTML = (maker.nations || []).map((n) =>
      `<label class="mk-nation" style="--c:${esc(n.color || "#888")}"><input type="checkbox" value="${esc(n.slug)}"${chosen.has(n.slug) ? " checked" : ""}>` +
      `<span class="sw"></span>${esc(n.name)}</label>`).join("");
    const count = (maker.nations || []).length;
    $m("mk-firsts").innerHTML = [2, 4, 6, 8].filter((n) => n <= count).map((n) => `<button type="button" class="mk-first" data-first="${n}">${n}</button>`).join("");
    const limits = maker.limits || {};
    $m("mk-rounds").value = defaults.rounds ?? 6;
    $m("mk-rounds").max = limits.max_rounds || 30;
    $m("mk-match").value = defaults.match_min ?? 5;
    $m("mk-match").max = limits.max_match_min || 60;
    $m("mk-review").value = defaults.review_min ?? 5;
    $m("mk-review").max = limits.max_review_min || 60;
    $m("mk-size").value = defaults.team_size ?? 5;
    $m("mk-size").max = limits.max_team_size || 20;
    box.querySelectorAll('input[name="mk-empty"]').forEach((radio) => { radio.checked = radio.value === (defaults.empty_slots || "starter"); });
  }

  function formValues() {
    return {
      name: $m("mk-name").value,
      teams: Array.from($m("mk-nations").querySelectorAll("input:checked")).map((input) => input.value),
      rounds: $m("mk-rounds").value, match_min: $m("mk-match").value, review_min: $m("mk-review").value, team_size: $m("mk-size").value,
      empty_slots: (box.querySelector('input[name="mk-empty"]:checked') || {}).value,
    };
  }

  function paintTotal() {
    const v = formValues();
    $m("mk-team-count").textContent = `· ${v.teams.length} picked, 2 to ${(maker.limits || {}).max_teams || 8}`;
    const total = totalMinutes(v.rounds, v.match_min, v.review_min);
    $m("mk-total").textContent = total ? `About ${total} minutes in all: ${plural(Number(v.rounds), "match")} and a review after each but the last.` : "";
  }

  function paintReady() {
    const plan = maker.plan;
    const stage = (maker.tournament || {}).stage;
    const wrap = $m("mk-ready-wrap");
    if (!plan || stage === "finished" || !generations) { wrap.hidden = true; return; }
    wrap.hidden = false;
    const chips = readiness(plan.teams, generations.teams, plan.empty_slots, generations.round);
    $m("mk-ready-round").textContent = generations.round || 1;
    $m("mk-ready-count").textContent = `· ${chips.filter((c) => c.tone === "good").length} of ${chips.length} ready`;
    const html = chips.map((c) => `<li class="mk-chip ${c.tone}"><b>${esc(c.name)}</b><span class="mk-chip-state">${esc(c.label)}</span>` +
      (c.detail ? `<small>${esc(c.detail)}</small>` : "") + "</li>").join("");
    if ($m("mk-ready")._html !== html) { $m("mk-ready")._html = html; $m("mk-ready").innerHTML = html; }
  }

  function paintGit() {
    const wrap = $m("mk-git-wrap");
    const git = maker.git || [];
    const revealed = Number((maker.tournament || {}).revealed_through || 0);
    if (!maker.is_publishing) {
      wrap.hidden = revealed < 1;
      $m("mk-git").innerHTML = `<li class="k">Round publishing is off, so no git branch is pushed. Set ARENA_ROUND_PUBLISH_CMD in the env file to turn it on; the archive zip has every round anyway.</li>`;
      return;
    }
    wrap.hidden = git.length === 0;
    $m("mk-git").innerHTML = git.map((g) => `<li><span class="mk-git-round">Round ${esc(g.round)}</span><code>${esc(g.branch)}</code>` +
      `<span class="${g.is_published ? "mk-ok" : "k"}">${g.is_published ? "✓ pushed" : "not pushed yet"}</span></li>`).join("");
  }

  function paint() {
    if (!maker) return;
    paintPlan();
    paintSteps();
    paintButtons();
    paintForm();
    paintReady();
    paintGit();
  }

  async function refresh() {
    const d = await call("GET", "/api/admin/tournament/maker");
    if (!d.ok) return;  // next poll; a dead key is handled by nav.js
    maker = d;
    window.ArenaPlanTeams = (d.plan && d.plan.teams) || null;  // the engineers table lists only these
    paint();
  }

  document.addEventListener("arena:generations", (event) => { generations = event.detail; paint(); });

  // ---- actions -----------------------------------------------------------------------------

  async function busy(button, work) {
    button.dataset.busy = "1";
    button.disabled = true;
    // Free the button first: paint() re-disables the step buttons the new step forbids, not the form's submit.
    try { await work(); } finally { button.dataset.busy = ""; button.disabled = false; await refresh(); }
  }

  $m("mk-new").addEventListener("click", () => { formOpen = $m("mk-form").hidden; paint(); if (formOpen) $m("mk-nations").querySelector("input")?.focus(); });
  $m("mk-cancel").addEventListener("click", () => { formOpen = false; formFilledFor = null; paint(); });
  $m("mk-nations").addEventListener("change", paintTotal);
  ["mk-rounds", "mk-match", "mk-review"].forEach((id) => $m(id).addEventListener("input", paintTotal));
  $m("mk-firsts").addEventListener("click", (event) => {
    const first = Number((event.target.closest("[data-first]") || {}).dataset?.first || 0);
    if (!first) return;
    $m("mk-nations").querySelectorAll("input").forEach((input, i) => { input.checked = i < first; });
    paintTotal();
  });

  $m("mk-form").addEventListener("submit", (event) => {
    event.preventDefault();
    const parsed = formBody(formValues(), maker && maker.limits);
    if (parsed.error) { say(parsed.error, true); return; }
    const fresh = maker.plan && !maker.plan.started_at && maker.tournament.stage !== "finished";
    if (fresh && !confirm(`Replace the plan ${maker.plan.id} with this one? People stay on their teams.`)) return;
    busy($m("mk-submit"), async () => {
      const d = await call("POST", "/api/admin/tournament/new", parsed.body);
      if (!d.ok) { say(d.error || "the tournament was not set up", true); return; }
      say(`Tournament ${d.plan.id} set up: ${d.plan.teams.map(nationName).join(", ")}. Next: open the doors.`);
      formOpen = false;
      formFilledFor = null;
    });
  });

  $m("mk-start").addEventListener("click", () => {
    const plan = maker && maker.plan;
    const missing = Math.max(0, Number(maker.teams_with_people || 0) - Number(maker.teams_ready || 0));
    const question = `Start ${plan ? plan.id : "the tournament"} now?` + (missing ? `\n${plural(missing, "team")} with people still ${missing === 1 ? "has" : "have"} no bot ready: the house bot plays for ${missing === 1 ? "it" : "them"}.` : "");
    if (!confirm(question)) return;
    busy($m("mk-start"), async () => {
      const d = await call("POST", "/api/admin/tournament/start");
      say(d.ok ? (d.text || "tournament started") : (d.error || "the tournament did not start"), !d.ok);
    });
  });

  $m("mk-clear").addEventListener("click", () => {
    const people = Number((maker || {}).people || 0);
    if (!confirm(`Clear the teams? ${plural(people, "person")} leave their teams and can join again. Results, prompts and bots stay in the history.`)) return;
    busy($m("mk-clear"), async () => {
      const d = await call("POST", "/api/admin/teams/clear");
      say(d.ok ? `Teams cleared: ${plural(Number(d.removed || 0), "person")} left. Next: set up a new tournament.` : (d.error || "the teams were not cleared"), !d.ok);
    });
  });

  $m("mk-archive").addEventListener("click", () => busy($m("mk-archive"), async () => {
    say("Building the archive (every round's prompts, bots, stats and replay)…");
    try {
      const r = await fetch("/api/admin/tournament/archive.zip", { headers: { "Authorization": "Bearer " + key() }, cache: "no-store" });
      if (!r.ok) { const d = await r.json().catch(() => ({})); say(d.error || "the archive failed", true); return; }
      const blob = await r.blob();
      const name = ((r.headers.get("Content-Disposition") || "").match(/filename="([^"]+)"/) || [])[1] || "arena-tournament.zip";
      const link = Object.assign(document.createElement("a"), { href: URL.createObjectURL(blob), download: name });
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(link.href), 60000);
      say(`Archive downloaded: ${name} (${Math.max(1, Math.round(blob.size / 1024))} KB).`);
    } catch (e) {
      say("the archive failed: web server unreachable", true);
    }
  }));

  // The Join QR, big, for the projector.
  let qrUrl = "";
  async function showQr() {
    const join = location.origin + "/join";
    $m("mk-overlay-url").textContent = join.replace(/^https?:\/\//, "");
    if (!qrUrl) {
      try {
        const r = await fetch("/api/qr?data=" + encodeURIComponent(join), { headers: { "Authorization": "Bearer " + key() } });
        if (r.ok) qrUrl = URL.createObjectURL(await r.blob());
      } catch (_) { /* the URL still shows */ }
    }
    if (qrUrl) $m("mk-overlay-img").src = qrUrl;
    $m("mk-overlay-img").hidden = !qrUrl;
    $m("mk-overlay").hidden = false;
  }
  const hideQr = () => { $m("mk-overlay").hidden = true; };
  $m("mk-qr").addEventListener("click", showQr);
  $m("mk-overlay").addEventListener("click", hideQr);
  document.addEventListener("keydown", (event) => { if (event.key === "Escape") hideQr(); });

  refresh();
  setInterval(refresh, 4000);
})();
