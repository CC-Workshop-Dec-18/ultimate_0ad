# Writing and sending your prompt

On your team page, write your strategy in plain words and press **Send prompt**. Your team's agent builds and
tests the bot in 1–2 minutes, and it plays the next match.

- **The last prompt your team sends before the match is the one that plays.** Decide together; one person sends.
- **Send it in the first two minutes of the review.** A prompt sent later plays in the match after next.
- Your prompt stays hidden while its round plays, and goes public with everyone else's when the match ends.
  Don't put personal information in it.
- At most 40,000 characters. No Python needed: your team's agent writes the code.

## What a good prompt looks like

> Villagers nonstop to 45: 45% food, 40% wood, the rest stone. Build a house whenever there's room for fewer
> than 12 more people. Three barracks by 6:00. Spearmen and slingers, nonstop. At 12:00, attack their civic
> centre with everything except 15 guards. When it falls, split into groups and hunt every building you've seen.
> If our army is wiped, go back to villagers and barracks and rebuild.

- **Numbers and times.** "Push at 12:00 with 45 soldiers" can be built. "Attack when strong" can't.
- **An opening, a second move and an endgame.** Bots that win the fight often forget to finish the enemy off.
- **A plan for when it goes wrong.** Teams that don't say "rebuild" stop playing after their first lost fight.
- **Learn from the reveal.** In our test, Rome lost four rounds, read the winner's prompt, saw it had no army
  until minute 11, and raided its villagers at 6:30. Rome won the last two rounds.
- **Give clever rules limits.** "Villagers hide in the civic centre when raiders come near" made our
  villagers hide all match: the arrows killed 266 raiders, and we still lost, because nobody gathered food.
  Say who, how many, and for how long.

## Allies and betrayal

Your bot can ally with other teams, pay them tribute and turn on them. Stances are one-way: an alliance holds only
while both teams say ally, and every team sees who allied with whom (the timeline says so). Nothing changes in the
first two minutes (the ceasefire). **Allies never share a win:** with two allies left, the match goes on until one
beats the other, or to the time cap. Say whom, until when, what you give and what ends it:

> Ally with Persia until 15:00 and send them 100 food a minute while they're our ally. If they break the alliance,
> stop paying and treat them as an enemy. At 15:00 declare war on Persia and attack their civic centre with
> everything except 10 guards.

## What not to do

- Don't write Python: describe the strategy.
- Don't send in the last 10 seconds of the review, and don't each send one.
- Don't send villagers to hunt: they can't. Food comes from berries and farms; cavalry hunts.
- Don't panic when your army dies: you're only out with no soldiers **and** no civic centre. Rebuild.

[← Back to the README](../README.md)
