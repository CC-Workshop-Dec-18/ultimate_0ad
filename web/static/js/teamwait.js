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
    if (stage === "finished") return { title: "Tournament finished", note: "Final standings are on the Tournament tab; every round is revealed." };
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
      const next = d.queued_for_round ? `round ${d.queued_for_round}` : "the next match";
      const made = bot ? ` (${esc(bot.uploaded_by || "your team")}, ${esc(new Date(bot.time).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }))})` : "";
      document.getElementById("waiting-bot").innerHTML = !bot
        ? `No bot yet: the house starter bot plays ${esc(next)} for you until your team sends a prompt.`
        : d.current_state === "played"
          ? `Your bot from round ${esc(d.current_round)} plays ${esc(next)} again unless your team sends a new prompt: <code>${esc((bot.hash || "").slice(0, 12))}</code>${made}`
          : `Your bot for ${esc(next)}: <code>${esc((bot.hash || "").slice(0, 12))}</code>${made}`;
    } catch (_) { /* next poll */ }
  }

  refreshStatus();
  refreshBot();
  setInterval(refreshStatus, 5000);
  setInterval(refreshBot, 15000);
  setInterval(paint, 1000);
  document.addEventListener("arena:upload", refreshBot);
})();
