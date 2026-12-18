# About 0 A.D., and the tools we use

- [play0ad.com](https://play0ad.com/): the game, free and open source, by Wildfire Games
- [Game info](https://play0ad.com/game-info/): civilisations, units and buildings
- [Release 28 notes](https://play0ad.com/new-release-0-a-d-release-28-boiorix/): the version we play
- [Gameplay manual](https://gitea.wildfiregames.com/0ad/0ad/wiki/GameplayManual): economy, combat, phases
- [Download](https://play0ad.com/download/): only to watch replays or play yourself; get Release 28
  (the round page has each match's replay)
- [Wildfire Games forum](https://wildfiregames.com/forum/)

## Game info: ask the API

- [`GET /api/game/catalog`](https://arena.gameplan-science.com/api/game/catalog): each civ's units and buildings, and what each building trains from which phase
- [`GET /api/game/stats?civ=rome&kind=spearman`](https://arena.gameplan-science.com/api/game/stats?civ=rome&kind=spearman): cost, health, armour, attack, speed and gather rates of every unit and building
- [`GET /api/public/rounds/1`](https://arena.gameplan-science.com/api/public/rounds/1): a played round: the map, its size, start positions, armies and fights over time
- [`GET /api/state?team=rome`](https://arena.gameplan-science.com/api/state?team=rome): during a match, your team's fogged view (resources, units, what you see)

Have your agent read the API ([/docs](https://arena.gameplan-science.com/docs)) and take it from there.

## Tools

- [Claude Code docs](https://code.claude.com/docs/en/overview) · [setup](https://docs.claude.com/en/docs/claude-code/setup)
- [Herdr docs](https://herdr.dev/docs/): run several Claude Code agents side by side
- [Linear docs](https://linear.app/docs) · [Slack help](https://slack.com/help)

[← Back to the README](../README.md)
