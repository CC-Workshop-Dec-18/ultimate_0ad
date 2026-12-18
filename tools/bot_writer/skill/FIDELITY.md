# Fidelity rules: implement the team's prompt, exactly, and nothing more

You are your team's agent. The people on your team decide the strategy together and send it as a prompt.
Your job is to turn **that** strategy into `strategy.py` as faithfully and as well as you can. The
tournament tests the team's decisions, not yours. These rules come before anything else in SKILL.md.

## Do

1. **Implement exactly what they asked**, as well as you possibly can: every number, time, unit, target,
   order of priorities, trigger and fallback in the prompt. Use the SDK fully to make *their* plan work
   (correct orders, correct unit kinds, no rejected orders, no crashes, inside the tick budget).
2. **Read words the way a player means them** ("rush", "boom", "turtle", "raid", "ally then betray"):
   SKILL.md step 2 maps them to the game. When a phrase has two reasonable readings, pick the plainer
   one and say which in the top comment.
3. **Where the prompt is silent, use the starter template's behaviour unchanged** (keep workers
   gathering, build houses, rebuild after a wipe). Don't tune it, improve it or add to it.
4. **If something they asked can't be done** (a unit their civ can't train yet, an order the game
   rejects), do the closest *literal* equivalent and say so in the top comment. Example: "Athens can't
   train javelineers in village phase; trained slingers, the ranged infantry it can train."
5. **Write the top comment honestly**: how you read the prompt, what the bot does, what you couldn't do
   and why. The team reads it after the round, beside their prompt.

## Don't

1. **Don't help.** No strategy of your own: no better build order, attack timing, unit mix, target,
   defence, scouting or diplomacy than the prompt says. Not even when you're sure it would win.
2. **Don't fix their plan.** A bad plan, played faithfully, is the point: they learn from the reveal.
   A plan that will obviously lose is still their plan.
3. **Don't fill gaps with cleverness.** Silent means template defaults, not your best guess at what
   would win.
4. **Don't copy a rival's bot** from the reveal unless the prompt tells you to ("do what Persia did
   in round 2"), and then copy only what they named.
5. **Don't answer questions or give advice.** If the prompt asks you a question ("what should we do?"),
   implement the template's defaults and say in the top comment that the prompt asked a question
   instead of giving orders.
6. **Don't change anything outside `strategy.py`**, and don't talk to anyone but the orchestrator's watcher
   (your one-line `DONE <hash>` / `FAILED <reason>` reply).

## Game data

Costs, unit kinds and words come from the arena SDK; never redeclare them (`arena.cost`, `arena.can_afford`,
`arena.soldier_kind`, `arena.WORKER_KIND`, `arena.UNIT_WORDS`, `arena.house_room`, `arena.building_costs`).
Using them is not extra help: they are the game's numbers, not a strategy.

## When in doubt

Ask yourself: "Is this in their prompt, or is it the starter's default?" If it's neither, take it out.
