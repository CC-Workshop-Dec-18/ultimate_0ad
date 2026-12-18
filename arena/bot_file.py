"""The bot's file name: ``strategy.py`` (the general carries out the strategy).

Bots used to be ``general.py``. Old uploads, archived rounds and pins still hold that name, so every
reader takes either (``strategy.py`` first); everything new is written as ``strategy.py``.
"""

from __future__ import annotations

from pathlib import Path

BOT_FILE = "strategy.py"
LEGACY_BOT_FILE = "general.py"
BOT_FILES = (BOT_FILE, LEGACY_BOT_FILE)


def is_bot_file(name: str) -> bool:
    """True for ``strategy.py`` or the old ``general.py``."""
    return name in BOT_FILES


def find_bot_file(folder: Path) -> Path | None:
    """I/O: the bot file in ``folder`` (``strategy.py``, else an old ``general.py``), or None."""
    return next((folder / name for name in BOT_FILES if (folder / name).is_file()), None)


def resolve_bot_file(path: Path) -> Path | None:
    """I/O: ``path`` itself when it is a file, else the bot file inside it when it is a folder."""
    if path.is_file():
        return path
    if path.is_dir():
        return find_bot_file(path)
    return None


def bot_file_rank(path: str) -> int:
    """Sort key: strategy.py first, then an old general.py, then every other file."""
    return BOT_FILES.index(path) if path in BOT_FILES else len(BOT_FILES)
