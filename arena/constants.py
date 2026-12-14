"""Frozen contract constants from SPEC.md section 4."""

from __future__ import annotations

DECISION_INTERVAL_STEPS_DEFAULT = 5
BOT_BUDGET_MS = 150
MAX_ORDERS_PER_TICK = 50
MAX_ENTITIES_PER_ORDER = 200
BENCH_AFTER_CRASHES = 3
BENCH_SECONDS = 30

# Runner publishes snapshots to the web over this local WebSocket (SPEC section 3).
PUBSUB_HOST = "127.0.0.1"
PUBSUB_PORT = 8100
WEB_HOST = "127.0.0.1"
WEB_PORT = 8000

# 0 A.D. player cap. Validated only when loading match.json (SPEC section 2).
MAX_PLAYERS_PER_MATCH = 8

ALLOWED_COMMANDS = frozenset(
    {
        "walk",
        "attack-walk",
        "attack",
        "gather",
        "train",
        "construct",
        "stance",
        "formation",
        "diplomacy",
        "tribute",
        "stop",
        "garrison",
        "ungarrison",
    }
)

UNIT_CLASSES = frozenset(
    {"infantry", "cavalry", "ranged", "melee", "worker", "siege", "ship"}
)

EVENT_KINDS = frozenset(
    {"runner", "bot", "game", "diplomacy", "github", "linear", "admin"}
)

DIPLOMACY_STANCES = frozenset({"ally", "neutral", "enemy"})
UNIT_STANCES = frozenset({"aggressive", "defensive", "standground", "passive"})

# /evaluate is runner-only. Never expose it to bots or the web API.
EVALUATE_RUNNER_ONLY = True
