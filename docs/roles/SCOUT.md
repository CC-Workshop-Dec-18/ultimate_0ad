# Scout: know the rivals

> **First read [README.md](README.md) in this folder:** the rules every role's agent follows.

**Your question:** what will the other teams do next round, and who is a threat or a possible ally?

## Do

1. After each match, read every rival's **prompt** for that round (`GET /api/tournaments/<id>/rounds/<n>`,
   or the page `/rounds/<n>`), then skim the code their agent made of it.
2. Watch the **replay** of the fights that mattered: when each team attacked, with what, where.
3. Track each rival across rounds: did they change strategy after losing? Who wrote their prompts?
   A team that keeps the same plan after a win will likely keep it again.
4. Note diplomacy: who allied with whom, who betrayed whom, who sent tribute (the timeline says it).
5. Write a **rivals report**, one line per team: "Sparta: cavalry raid at 8:00 on our berries
   (R2 and R3 prompts). Expect it again. Counter: spearmen near the berries by 7:00."

## Hand off

- Linear: create a sub-issue under your team's Scout parent issue (`Scout: Know the rivals`) in your team's Linear project
  (how: [README.md](README.md) rule 5), titled `R<N> Scout: <the biggest threat>`; body: the per-team lines, links to the rounds and replays.
- Slack (#team-<nation>): the top threat and the top opportunity, plus the Linear link.

## Don't

- Don't guess at a rival's prompt before its round is revealed; it isn't public until the match ends.
- Don't present a guess as a fact: mark it "likely" and say why.
