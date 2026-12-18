/* "Your bot looks stuck": pure checks over the team page's live samples (game time, population, cap,
 * unspent resources). Flags a population flat at the cap, or more than 1500 resources unspent, for 3+
 * game minutes. The engineer gets the same warnings from the round's reveal in the next prompt's context. */
(function (g) {
  const FLAT_S = 180, UNSPENT = 1500;

  // samples: [{t, pop, cap, stock}] oldest first. Returns the warnings that held for the last FLAT_S seconds.
  function stuckWarnings(samples) {
    if (!samples.length) return [];
    const now = samples[samples.length - 1];
    const recent = samples.filter((s) => s.t >= now.t - FLAT_S);
    if (now.t - recent[0].t < FLAT_S - 10 || samples[0].t > now.t - FLAT_S) return [];  // not 3 minutes of data yet
    const out = [];
    if (now.pop > 0 && recent.every((s) => s.pop === now.pop && s.cap > 0 && s.pop >= s.cap)) {
      out.push(`Population has been stuck at the cap (${now.pop}/${now.cap}) for 3+ minutes: your bot needs more houses.`);
    } else if (now.pop > 0 && recent.every((s) => s.pop === now.pop)) {
      out.push(`Population has not changed (${now.pop}) for 3+ minutes: your bot may have stopped training.`);
    }
    if (recent.every((s) => s.stock > UNSPENT)) {
      out.push(`${Math.round(now.stock)} resources unspent for 3+ minutes: your bot should build and train more.`);
    }
    return out;
  }

  // Keep one sample per game second, at most 10 minutes; a new match (time going back) starts over.
  function addSample(samples, sample) {
    const last = samples[samples.length - 1];
    if (last && sample.t < last.t) return [sample];
    if (last && sample.t - last.t < 1) return samples;
    return samples.concat([sample]).filter((s) => s.t >= sample.t - 600);
  }

  g.arenaStuck = { stuckWarnings, addSample, FLAT_S, UNSPENT };
})(typeof window !== "undefined" ? window : globalThis);
