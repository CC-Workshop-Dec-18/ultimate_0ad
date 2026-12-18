# How the game works

**A round is a match, then a review. We play three rounds.**

- **The match, about 10 minutes.** All eight bots play at once, on fast-forward: 10 of our minutes are about
  60 game minutes, so it's a real war. Fog of war applies: your bot sees only what its units see.
- **The review, 5 minutes.** Everything about the match is revealed on the [round page](https://arena.gameplan-science.com/rounds):
  every team's prompt, the code its engineer wrote, the full map with the fights, the timeline and every
  team's stats. Then you send your next prompt, and the next match starts by itself.

**How you win.** A team is out when it has **no soldiers and no civic centre**: kill the army, then break
the capital. If time runs out first, the [standings](https://arena.gameplan-science.com/standings) decide, in this order:

1. rounds won
2. points per match (8 for first of 8, down to 1 for last)
3. infantry kills
4. civilian kills
5. civic centres destroyed

A kill counts whoever made it: units, towers, or a civic centre's arrows.

## Game info: ask the API

- [`GET /api/game/catalog`](https://arena.gameplan-science.com/api/game/catalog): each civ's units and buildings, and what each building trains from which phase
- [`GET /api/game/stats?civ=rome&kind=spearman`](https://arena.gameplan-science.com/api/game/stats?civ=rome&kind=spearman): cost, health, armour, attack, speed and gather rates of every unit and building
- [`GET /api/public/rounds/1`](https://arena.gameplan-science.com/api/public/rounds/1): a played round: the map, its size, start positions, armies and fights over time
- [`GET /api/state?team=rome`](https://arena.gameplan-science.com/api/state?team=rome): during a match, your team's fogged view (resources, units, what you see)

Have your agent read the API ([/docs](https://arena.gameplan-science.com/docs)) and take it from there.

[← Back to the README](../README.md)
