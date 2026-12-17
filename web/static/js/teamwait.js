/* Team page between matches: hide the live match (map, army, kills, history) and show one clean card,
 * "Waiting for round N", with the team's queued upload (hash and time). Live cards carry class live-only;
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
    if (stage === "finished") return { title: "Tournament finished", note: "Final standings are on the Tournament tab; every round is revealed." };
    const next = t.next_match_round || (t.round || 0) + 1;
    if (stage === "review") {
      const left = t.review_left_s == null ? null : t.review_left_s - (Date.now() - statusAt) / 1000;
      return { title: `Waiting for round ${next}`, note: (left == null ? "Review." : `Review: round ${next} starts in ${clock(left)}.`) + " Read the revealed round, then upload your next bot." };
    }
    return { title: `Waiting for round ${next}`, note: "The organiser starts the tournament. Upload your bot now; it plays in round " + next + "." };
  }

  function paint() {
    if (!status) return;
    const view = waitingView(status);
    document.body.classList.toggle("waiting", !!view);
    card.hidden = !view;
    if (!view) return;
    document.getElementById("waiting-title").textContent = view.title;
    document.getElementById("waiting-note").textContent = view.note;
  }

  async function refreshStatus() {
    try {
      const r = await fetch("/api/rounds", { headers: { "X-Team-Key": key() }, cache: "no-store" });
      if (!r.ok) return;
      status = (await r.json()).tournament || {};
      statusAt = Date.now();
      paint();
    } catch (_) { /* next poll */ }
  }

  async function refreshBot() {
    try {
      const r = await fetch("/api/bot", { headers: { "X-Team-Key": key() }, cache: "no-store" });
      if (!r.ok) return;
      const d = await r.json();
      const bot = d.current;
      const where = d.queued_for_round ? `queued for round ${d.queued_for_round}` : "queued for the next match";
      document.getElementById("waiting-bot").innerHTML = bot
        ? `Your bot, ${esc(where)}: <code>${esc((bot.hash || "").slice(0, 12))}</code> uploaded ${esc(new Date(bot.time).toLocaleTimeString())}`
        : "No upload yet: the house starter bot plays for you until you upload one.";
    } catch (_) { /* next poll */ }
  }

  refreshStatus();
  refreshBot();
  setInterval(refreshStatus, 5000);
  setInterval(refreshBot, 15000);
  setInterval(paint, 1000);
  document.addEventListener("arena:upload", refreshBot);
})();
