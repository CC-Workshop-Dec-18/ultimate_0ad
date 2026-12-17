# Team bot template

`general.py` is the starter bot. The server hands it out at `/bot/starter/general.py`, with the rules at `/bot/AGENTS.md`.

1. Get `general.py`: download it from the server, or copy this folder to `factions/<your-slug>/` if you work in the repo.
2. Tune `StarterPolicy` first, then change the rule functions (`is_ready_to_fight`, `economy_orders`, `choose_attack_target`, ...). Keep `act(view)` thin.
3. Upload it: `curl -sS -H "X-Team-Key: $TEAM_KEY" --data-binary @general.py $ARENA_URL/api/submit`, or paste it on your team page. See [factions/README.md](../README.md).
4. Optional: `http_agent.py` is an HTTP sidecar example (`ARENA_BASE_URL`, `ARENA_TEAM_KEY`).

Tests for the template: `tests/test_template_bot.py`. Rules: [AGENTS.md](../../AGENTS.md).
