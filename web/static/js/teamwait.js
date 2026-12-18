/* Team page between matches: hide the live match (map, army, kills, history) and show one clean card,
 * "Waiting for round N", with the bot that plays it (hash, who, when) or the house bot. Live cards carry class live-only;
 * body.waiting hides them. Reads GET /api/rounds (every 5 s) and GET /api/bot (every 15 s). */
(function () {
  const card = document.getElementById("waiting");
  if (!card) return;
  const key = () => window.ARENA_KEY || "";
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const clock = (s) => { s = Math.max(0, Math.round(s)); return Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0"); };
  let status = null, statusAt = 0;

  // Pure: is there no match to show, and what does the card say?
  function waitingView(t) {
    const stage = t.stage || "idle";
    const planned = Number(t.rounds_total || t.rounds_planned || 0);
    if (stage === "match" || planned <= 0) return null;  // a match is playing, or no tournament: the live view
    if (stage === "finished") return { title: "Tournament finished", note: "Every round is revealed. Final standings: /standings · every round: /rounds.", over: true };
    const next = t.next_match_round || (t.round || 0) + 1;
    if (stage === "review") {
      const left = t.review_left_s == null ? null : t.review_left_s - (Date.now() - statusAt) / 1000;
      return { title: `Waiting for round ${next}`, note: (left == null ? "Review." : `Review: round ${next} starts in ${clock(left)}.`) + " Read the revealed round, then send your team's next prompt." };
    }
    return { title: `Waiting for round ${next}`, note: "The organiser starts the tournament. Send your team's prompt now; its bot plays in round " + next + "." };
  }

  function paint() {
    if (!status) return;
    const view = waitingView(status);
    document.body.classList.toggle("waiting", !!view);
    card.hidden = !view;
    if (!view) return;
    document.getElementById("waiting-title").textContent = view.title;
    const note = document.getElementById("waiting-note");
    if (view.over) {
      note.innerHTML = 'Every round is revealed. Final standings: <a href="/standings">Standings</a> · every round: <a href="/rounds">Rounds</a>.';
      document.getElementById("waiting-bot").textContent = "";
    } else {
      note.textContent = view.note;
    }
  }

  async function refreshStatus() {
    try {
      const r = await fetch("/api/rounds", { headers: { "X-Team-Key": key() }, cache: "no-store" });
      if (!r.ok) return;
      status = (await r.json()).tournament || {};
      statusAt = Date.now();
      followStage();
      paint();
    } catch (_) { /* next poll */ }
  }

  // The bot that plays next, in words (never a hash): our prompt from <time> by <name>, an organiser upload, or the starter.
  async function refreshBot() {
    try {
      const slug = key();
      const [bot, prompts] = await Promise.all([
        fetch("/api/bot?team=" + encodeURIComponent(slug), { cache: "no-store" }).then((r) => (r.ok ? r.json() : null)),
        fetch("/api/prompts?team=" + encodeURIComponent(slug), { cache: "no-store" }).then((r) => (r.ok ? r.json() : null)),
      ]);
      if (!bot) return;
      if (status && status.stage === "finished") { document.getElementById("waiting-bot").textContent = ""; return; }
      const current = bot.current;
      const next = bot.queued_for_round ? `round ${bot.queued_for_round}` : "the next match";
      const from = current && ((prompts || {}).prompts || []).find((p) => p.generation && p.generation.upload_id === current.id);
      const at = (iso) => new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
      const last = ((prompts || {}).played || [])[0];
      const houseBot = last && (last.kind === "starter" || last.kind === "idle") && bot.current_state !== "queued";
      const what = !current || houseBot ? "the starter bot"
        : from ? `our prompt from ${at(from.time)}${from.name ? " by " + from.name : ""}`
        : "an organiser upload";
      const again = current && !houseBot && bot.current_state === "played" ? ` (it played round ${bot.current_round}; send a new prompt to change it)` : "";
      document.getElementById("waiting-bot").textContent = `${next[0].toUpperCase() + next.slice(1)} plays ${what}${again}.`;
    } catch (_) { /* next poll */ }
  }

  // The status badge next to the team pill follows the tournament stage like /live: Live, Review 2:49, Finished.
  function reviewLeft() {
    return status && status.review_left_s != null ? status.review_left_s - (Date.now() - statusAt) / 1000 : null;
  }
  function decorateBadge() {
    const badge = document.getElementById("live");
    if (!badge || !status) return;
    const left = reviewLeft();
    if (status.stage === "review" && left != null) badge.textContent = "review " + clock(left);
  }
  const baseSetLive = window.setLive;
  if (typeof baseSetLive === "function") {
    window.setLive = (connection) => { baseSetLive(connection); decorateBadge(); };
  }
  function followStage() {
    if (!status) return;
    window.liveStage = status.stage && status.stage !== "idle" ? status.stage : null;
    if (window.setLive) window.setLive(window.lastLiveState || "");
  }

  refreshStatus();
  refreshBot();
  setInterval(refreshStatus, 5000);
  setInterval(refreshBot, 15000);
  setInterval(() => { paint(); decorateBadge(); }, 1000);
  document.addEventListener("arena:upload", refreshBot);
})();
