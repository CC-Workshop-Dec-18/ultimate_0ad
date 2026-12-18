/* Team page (/team/<slug>): send the team's prompt (POST /api/prompt), show "your prompt for round N", its
 * status (queued, writing, ready, failed) and the code it became (GET /api/prompts, /api/prompts/code).
 * Teams have no secret, so the server shows a prompt's text only once its match ends; until then this page
 * shows the text this browser sent (localStorage), and who sent the others and when. */
(function () {
  const g = window;
  const el = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const when = (iso) => { const d = new Date(iso); return isNaN(d) ? esc(iso) : d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }); };
  const text = el("pr-text"), send = el("pr-send"), verdict = el("pr-verdict");
  if (!text || !send) return;
  const parts = location.pathname.split("/").filter(Boolean);
  // /team/<slug> or the tournament team view /tournaments/<id>/team/<slug>.
  const team = parts[0] === "team" ? parts[1] : parts[0] === "tournaments" && parts[2] === "team" ? parts[3]
    : (new URLSearchParams(location.search).get("team") || "");
  let current = null, shownCodeFor = "";
  const sentHere = () => { try { return JSON.parse(localStorage.getItem("arena_prompts_" + team) || "{}"); } catch (_) { return {}; } };
  const textOf = (p) => (p.text != null ? p.text : sentHere()[p.id]);
  // Who I am: the /join link's #name=, else the name /join saved in this browser, else what I typed last time.
  function rememberedName() {
    const fromLink = new URLSearchParams(location.hash.slice(1)).get("name");
    if (fromLink) { try { localStorage.setItem("arena_name", fromLink); } catch (_) { /* private mode */ } return fromLink; }
    try { return localStorage.getItem("arena_name") || (JSON.parse(localStorage.getItem("arena_me") || "{}") || {}).name || ""; } catch (_) { return ""; }
  }
  el("pr-name").value = rememberedName();
  window.addEventListener("storage", (event) => { if (event.key === "arena_name" && !el("pr-name").value) el("pr-name").value = event.newValue || ""; });

  async function api(path, options) {
    const r = await fetch(path, { ...(options || {}), cache: "no-store" });
    const isText = (r.headers.get("content-type") || "").startsWith("text/");
    return { status: r.status, body: isText ? await r.text() : await r.json().catch(() => ({})) };
  }

  const STEP = { queued: "queued", writing: "writing", checking: "testing", ready: "ready", failed: "failed" };

  // Pure: the agent's progress with times, e.g. "queued 3:16 PM → writing 3:17 PM → testing 3:18 PM → ready 3:19 PM".
  function engineerLine(prompt) {
    const steps = prompt.steps || [];
    const waitedMin = (Date.now() - new Date(prompt.time).getTime()) / 60000;
    if (!steps.length) {
      return waitedMin >= 3
        ? `<div class="eng bad">Agent: not picked up after ${Math.floor(waitedMin)} minutes. Ask the organiser; your last bot (or the starter) plays until then.</div>`
        : `<div class="eng">Agent: waiting to start (usually within a minute)…</div>`;
    }
    const last = steps[steps.length - 1].status;
    const trail = steps.map((st) => `${esc(STEP[st.status] || st.status)} ${when(st.time)}`).join(" → ");
    const going = last === "ready" || last === "failed" ? "" : "…";
    const cls = last === "ready" ? "ok" : last === "failed" ? "bad" : "";
    const reason = last === "failed" && (prompt.generation || {}).reason ? `<div class="k">${esc(prompt.generation.reason)} Your last good bot plays.</div>` : "";
    const done = last === "ready" ? " (tested: this bot plays)" : "";
    return `<div class="eng ${cls}">Agent: ${trail}${going}${done}</div>${reason}`;
  }

  // Pure: a played bot in words, never a hash.
  function playedWords(played) {
    if (!played || played.kind === "none" || played.kind === "idle") return "no bot (it sat out)";
    if (played.kind === "starter") return "the starter bot";
    if (played.kind === "upload") return "an organiser upload";
    return `our prompt from ${when(played.sent)}${played.by ? " by " + esc(played.by) : ""}` + (played.prompt_round ? ` (round ${esc(played.prompt_round)})` : "");
  }

  // Pure: the newest pinned round, and whether our prompt for that round is what played in it.
  function roundNote(d) {
    const latest = (d.played || [])[0];
    if (!latest) return "";
    const ours = (d.prompts || []).find((p) => Number(p.round) === Number(latest.round));
    const live = d.stage === "match";
    const line = `${live ? "This match" : "Last match"} (round ${esc(latest.round)}) ${live ? "plays" : "played"} ${playedWords(latest)}.`;
    if (ours && !(latest.kind === "prompt" && latest.prompt_id === ours.id)) {
      return `<div class="up-verdict warn">Your round ${esc(latest.round)} prompt wasn't built in time; round ${esc(latest.round)} ${live ? "plays" : "played"} ${playedWords(latest)}.</div>`;
    }
    return `<p class="played-now">${line}</p>`;
  }

  // One rule for everyone: a bot's code shows once the match it plays has ended (409 until then).
  async function showCode(prompt) {
    const box = el("pr-code-box"), later = el("pr-code-later");
    if (!prompt || !prompt.generation || prompt.generation.status !== "ready") { box.hidden = true; later.hidden = true; return; }
    if (shownCodeFor === prompt.id) return;
    const r = await api(`/api/prompts/code?team=${encodeURIComponent(team)}&prompt_id=${encodeURIComponent(prompt.id)}`);
    if (r.status === 409) {
      box.hidden = true; later.hidden = false;
      later.textContent = `Your bot is ready. Its code appears after the match (round ${prompt.round}), for everyone at the same time.`;
      return;
    }
    if (r.status !== 200) return;
    el("pr-code").textContent = r.body;
    box.hidden = false; later.hidden = true;
    shownCodeFor = prompt.id;
  }

  const clock = (seconds) => { const v = Math.max(0, Math.round(seconds)); return Math.floor(v / 60) + ":" + String(v % 60).padStart(2, "0"); };

  // Pure: which round a prompt sent now plays in, and its cutoff, in words.
  /** Pure: is there no round left for a prompt sent now (past the last round, or the tournament is over)? */
  function isTooLate(d) {
    return d.stage === "finished" || (d.rounds_total != null && Number(d.next_prompt_round) > Number(d.rounds_total));
  }

  function cutoffWords(d) {
    const next = d.next_prompt_round;
    if (!next) return "";
    if (isTooLate(d)) {
      return `The tournament ends after round ${d.rounds_total || d.upcoming_round}: a prompt sent now won't play.`;
    }
    if (d.manual_start && (d.stage === "match" || d.stage === "review")) {
      return `Sent now, it plays in round ${next}, when the organiser starts it.`;
    }
    if (d.stage === "match") return `Sent now, it plays in round ${next} (the next match). Last call: ${clock(d.cutoff_s || 0)} into the review after this match.`;
    if (d.stage === "review" && d.review_left_s != null) {
      const cutoffLeft = d.review_left_s - ((d.review_s || 0) - (d.cutoff_s || 0));
      return cutoffLeft > 0 ? `Sent now, it plays in round ${next} (the next match). Cutoff in ${clock(cutoffLeft)}.`
        : `Sent now, it plays in round ${next}: the cutoff for the next match has passed.`;
    }
    return `Sent now, it plays in round ${next}.`;
  }

  let editing = false, tooLate = false;
  function showForm(open) {
    editing = open;
    el("pr-form").hidden = !open && !!current;
    el("pr-edit").hidden = open || !current;
  }

  async function refresh() {
    if (!team) return;
    // The tournament team view opens the box only for the running tournament (tournaments.js decides).
    if (parts[0] === "tournaments" && window.arenaPromptOpen !== true) { el("upload").hidden = true; return; }
    const r = await api(`/api/prompts?team=${encodeURIComponent(team)}`);
    if (r.status !== 200) return;
    const d = r.body;
    const over = d.stage === "finished";
    el("upload").classList.toggle("over", over);
    el("upload").hidden = over;  // the waiting card says it once: "Tournament finished … Standings · Rounds"
    const jump = el("upload-jump");
    if (jump) jump.hidden = over;
    if (over) {
      el("pr-over").innerHTML = 'The tournament is over. Final standings: <a href="/standings">Standings</a> · every round: <a href="/rounds">Rounds</a>.';
      return;
    }
    current = d.current;
    const body = (p) => {
      const t = textOf(p);
      if (t != null) return `<pre class="prompt-text">${esc(t)}</pre>`;
      return `<div class="dim-note">The text is hidden until match ${esc(p.round)} ends, from everyone (anyone can open this page). ${esc(p.name || "Whoever sent it")} can share it on your team's Slack.</div>`;
    };
    el("pr-round").textContent = cutoffWords(d);
    tooLate = isTooLate(d);
    send.disabled = tooLate;
    send.title = tooLate ? "No round is left for a new prompt" : "";
    el("pr-played").innerHTML = roundNote(d);
    window.arenaPlayedNow = (d.played || [])[0] && d.stage === "match" ? playedWords(d.played[0]) : "";
    el("pr-current").innerHTML = current
      ? `<b>Our prompt for round ${esc(current.round)}</b> · by ${esc(current.name || "someone")} · ${when(current.time)}${body(current)}${engineerLine(current)}`
      : `<span class="k">No prompt for round ${esc(d.upcoming_round)} yet: your team plays its last bot (or the starter).</span>`;
    if (!editing) showForm(false);
    el("pr-hist").innerHTML = (d.prompts || []).slice(0, 10).map((p) => {
      const status = (p.generation || {}).status || "";
      const missed = Number(p.round) < Number(d.upcoming_round) && status !== "ready" && status !== "failed";
      const shown = missed ? `<span class="missed">not built before round ${esc(p.round)} started</span>` : esc(STEP[status] || status || "waiting");
      return `<li>round ${esc(p.round)} · ${esc(p.name || "someone")} · ${when(p.time)} · ${shown} — ${esc((textOf(p) || "(text shown after the match)").slice(0, 90))}</li>`;
    }).join("");
    const ready = (d.prompts || []).find((p) => p.generation && p.generation.status === "ready");
    await showCode(current && current.generation && current.generation.status === "ready" ? current : ready);
  }

  send.addEventListener("click", async () => {
    if (tooLate) return;
    const name = el("pr-name").value.trim();
    localStorage.setItem("arena_name", name);
    send.disabled = true;
    try {
      const r = await api("/api/prompt", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ team, name, prompt: text.value }) });
      const errors = (r.body && r.body.errors) || [];
      verdict.className = "up-verdict " + (r.status === 200 ? "ok" : "bad");
      verdict.innerHTML = r.status === 200
        ? `Sent by ${esc(r.body.name || "you")} at ${when(r.body.time)}, for round ${esc(r.body.round)}.` +
          `<div class="k">Your team's agent writes the bot from your team's newest prompt for that round (about 2 to 2.5 minutes). Send another to replace it.</div>`
        : esc(errors.join("; ") || "HTTP " + r.status);
      if (r.status !== 200) verdict.scrollIntoView({ block: "nearest", behavior: "smooth" });
      if (r.status === 200) {
        const mine = sentHere(); mine[r.body.id] = text.value;
        localStorage.setItem("arena_prompts_" + team, JSON.stringify(mine));
        text.value = "";  // the sent prompt now shows as a card above; the form folds away
        editing = false;
        await refresh();
        verdict.scrollIntoView({ block: "nearest", behavior: "smooth" });
      }
    } finally { send.disabled = tooLate; }
  });
  el("pr-edit").addEventListener("click", () => {
    showForm(true);
    if (!text.value && current && textOf(current) != null) text.value = textOf(current);
    text.focus();
  });
  // The tournament team view opens the box once it knows the tournament runs: fill it right away.
  window.addEventListener("arena-prompt-open", () => { refresh(); });
  refresh();
  setInterval(refresh, 5000);
})();
