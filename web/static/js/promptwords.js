/* Which bot played a round, in words, the same on the round page (/rounds/<n>), the tournament page's round
   accordion and the team page: a team that sent nothing new ("No new prompt this round. Its round 1 bot played
   again.") and a prompt whose bot was not ready when the round started ("... (ready at 5:26), so its previous bot
   played (the starter bot)."). Pure; window.ArenaPromptWords in the browser, module.exports for node tests. */
(function (root) {
  /** The bot that played instead, from the server's played (prompt | earlier prompt | organiser upload | starter | idle)
      and bot_round (the round whose prompt made it). Pure. */
  function previousBot(played, botRound) {
    if (Number(botRound)) return `its round ${Number(botRound)} bot`;
    if (played === "starter" || played === "starter bot") return "the starter bot";
    if (played === "organiser upload") return "an organiser upload";
    if (played === "idle") return "none: it sat out";
    return "its previous bot";
  }

  /** A team that sent no prompt for the round but had a bot of its own. Pure. */
  function noNewPromptWords(botRound) {
    return `No new prompt this round. Its round ${Number(botRound)} bot played again.`;
  }

  /** Why a round's prompt did not play. promptBot: {status, ready_at, reason}; timeText formats an ISO time. Pure. */
  function notPlayedWords(promptBot, previous, timeText) {
    const bot = promptBot || {};
    const at = bot.ready_at ? (timeText ? timeText(bot.ready_at) : bot.ready_at) : "";
    if (bot.status === "failed") return `The agent couldn't build this prompt's bot${bot.reason ? ` (${bot.reason})` : ""}, so its previous bot played (${previous}).`;
    return `This prompt's bot wasn't ready when the round started${at ? ` (ready at ${at})` : ""}, so its previous bot played (${previous}).`;
  }

  const api = { previousBot, noNewPromptWords, notPlayedWords };
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.ArenaPromptWords = api;
})(typeof window !== "undefined" ? window : globalThis);
