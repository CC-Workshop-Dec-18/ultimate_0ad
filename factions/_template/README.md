# Team bot template

`strategy.py` is the starter bot. The server hands it out at `/bot/starter/strategy.py`, with the rules at `/bot/AGENTS.md`.

1. Get `strategy.py`: download it from the server, or copy this folder to `factions/<your-slug>/` if you work in the repo.
2. Tune `StarterPolicy` first, then change the rule functions (`is_ready_to_fight`, `economy_orders`, `choose_attack_target`, ...). Keep `act(view)` thin.
3. Participants don't edit this file: they send a prompt from the team page `/team/<slug>`, and the team's engineer starts from this bot. See [factions/README.md](../README.md).
4. Optional: `http_agent.py` is a read-only watcher (`ARENA_BASE_URL`, `ARENA_TEAM=<slug>`): a one-line summary each second plus new rejects. Bots play only by upload; there are no live orders.

Tests for the template: `tests/test_template_bot.py`. Rules: [AGENTS.md](../../AGENTS.md).
