"""The bot for a slot that sits out the main game (admin setting `sit_out`): it gives no orders."""

import arena


def act(view: arena.View) -> list[arena.Order]:
    return []
