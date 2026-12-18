"""In-process import and OS guards for the bot worker.

Bubblewrap is the real sandbox. This module is the subprocess fallback (and a
second line of defense under bwrap): it blocks network modules, subprocesses,
and ``os.system`` so a hostile ``strategy.py`` cannot reach the network even
when bwrap is missing in CI.
"""

from __future__ import annotations

import importlib.abc
import importlib.machinery
import os
import sys
from typing import Any, Sequence

BLOCKED_MODULES = frozenset(
    {
        "socket",
        "ssl",
        "http",
        "http.client",
        "http.server",
        "urllib.request",
        "urllib.error",
        "urllib.robotparser",
        "requests",
        "aiohttp",
        "subprocess",
        "multiprocessing",
        "ctypes",
        "cffi",
        "pty",
        "webbrowser",
        "ftplib",
        "smtplib",
        "poplib",
        "imaplib",
        "nntplib",
        "telnetlib",
        "xmlrpc",
        "xmlrpc.client",
        "xmlrpc.server",
    }
)

BLOCKED_PREFIXES = (
    "socket.",
    "ssl.",
    "http.",
    "urllib.request",
    "urllib.error",
    "multiprocessing.",
    "ctypes.",
    "subprocess.",
)

_OS_BLOCKLIST = (
    "system",
    "popen",
    "execl",
    "execle",
    "execlp",
    "execlpe",
    "execv",
    "execve",
    "execvp",
    "execvpe",
    "fork",
    "forkpty",
    "kill",
    "killpg",
    "spawnl",
    "spawnle",
    "spawnlp",
    "spawnlpe",
    "spawnv",
    "spawnve",
    "spawnvp",
    "spawnvpe",
    "posix_spawn",
    "posix_spawnp",
)


def is_blocked_module(fullname: str) -> bool:
    """True for a module a bot may not import: network, subprocess, FFI. The upload check
    (web/submissions.py) and this import hook share the rule."""
    top_level = fullname.split(".", 1)[0]
    if fullname in BLOCKED_MODULES or top_level in BLOCKED_MODULES:
        return True
    return any(fullname.startswith(prefix) for prefix in BLOCKED_PREFIXES)


class RestrictedImportFinder(importlib.abc.MetaPathFinder):
    """Meta-path hook that refuses network, subprocess and FFI modules by name."""

    def find_spec(  # type: ignore[override]
        self,
        fullname: str,
        path: Sequence[str] | None,
        target: Any = None,
    ) -> importlib.machinery.ModuleSpec | None:
        if is_blocked_module(fullname):
            raise ImportError(f"import of {fullname!r} is not allowed in arena bots")
        return None


def _blocked(*_args: Any, **_kwargs: Any) -> Any:
    raise RuntimeError("this OS entry point is not allowed in arena bots")


def apply_restrictions() -> None:
    """Install the import hook and neutralize process-spawning OS helpers."""
    if any(isinstance(finder, RestrictedImportFinder) for finder in sys.meta_path):
        return
    sys.meta_path.insert(0, RestrictedImportFinder())
    for name in _OS_BLOCKLIST:
        if hasattr(os, name):
            setattr(os, name, _blocked)
