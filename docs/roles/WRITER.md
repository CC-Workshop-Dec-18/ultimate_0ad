# Writer: one prompt per round

> **First read [README.md](README.md) in this folder:** the rules every role's agent follows.

**Your job:** turn the team's decision into the round's prompt and send it on time.

## Do

1. Read this round's sub-issues under your team's `Scout:` and `Analyst:` parent issues in Linear, and the thread in your team's Slack channel.
2. Get the team's call: what do we do this round? Ask until it's one plan, not three.
3. Write the prompt as **orders in game terms**, not Python:
   - the economy (how many workers, what they gather, houses, when to grow);
   - the army (what units, how many, when);
   - when and whom to attack, and what to hit first;
   - defence and what to do if the army is wiped;
   - diplomacy (whom to ally, when to break it), with exact times and numbers.
   Be specific: "attack at 12:00 with at least 20 spearmen" beats "attack when strong". Anything
   the prompt leaves out, your team's agent fills with the starter's defaults, nothing cleverer.
4. Read it back to the team, then **send it** on your team page `/team/<slug>`, in the first two
   minutes of the review (later goes to the round after). The last prompt sent for a round wins.
   Only people on the team can send its prompt: the page fills in the name you joined with. If
   your agent sends it (`curl -F team=<slug> -F name=<your joined name> -F prompt=@prompt.md
   https://arena.gameplan-science.com/api/submit`), it must use **your** joined name, or it gets a 403.
5. After the match, check the team page: the code it became, and the top comment where the agent
   says how it read the prompt and what it couldn't do.

## Hand off

- Linear: create a sub-issue under your team's Writer parent issue (`Writer: One prompt per round`) in your team's Linear project
  (how: [README.md](README.md) rule 5), titled `R<N> Writer: <the plan in one line>`; body: the full prompt, why the team chose it, and what
  the agent said it couldn't do.
- Slack (#team-<nation>): "Sent for round N" and the Linear link.

## Don't

- Don't send code or ask the agent to "make it good": it implements your prompt exactly, nothing more.
- Don't miss the window: a late prompt plays a round later.
