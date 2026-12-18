"""The admin host (Mason, Dec 17 night, explicit): whoever opens admin.gameplan-science.com IS the admin. No key, no sign-in.

Every request whose Host is an admin host (env ARENA_ADMIN_HOSTS, comma list, default admin.gameplan-science.com;
compared without the port, lowercased; empty = off) and carries no key of its own gets `Authorization: Bearer
<admin key>` added before anything else sees it: the edge guard counts it as the admin, the response cache keeps it
private, and every /api/admin/* route answers as for the admin. Every other host (arena.gameplan-science.com,
127.0.0.1) is untouched: there a key still works and nothing else does.
NOTE: the hostname is the only protection: anyone who reaches the admin host is the admin. Put Cloudflare Access (or
similar) in front of it to limit who that is.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping

from starlette.types import ASGIApp, Receive, Scope, Send

from web.keys import by_role

DEFAULT_ADMIN_HOSTS = ("admin.gameplan-science.com",)


def admin_hosts(env: Mapping[str, str]) -> frozenset[str]:
    """The admin hosts from ARENA_ADMIN_HOSTS (comma list); the default when unset. Pure."""
    raw = env.get("ARENA_ADMIN_HOSTS")
    names = DEFAULT_ADMIN_HOSTS if raw is None else raw.split(",")
    return frozenset(name.strip().lower() for name in names if name.strip())


def host_of(host_header: str) -> str:
    """'Admin.Example.com:443' → 'admin.example.com'. Pure."""
    host = str(host_header or "").strip().lower()
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def is_admin_host(host_header: str, hosts: Iterable[str]) -> bool:
    return bool(host_header) and host_of(host_header) in set(hosts)


def has_own_key(headers: Iterable[tuple[bytes, bytes]]) -> bool:
    """A request that brings a key (X-Team-Key or a non-empty Authorization) keeps it. Pure."""
    for name, value in headers:
        lowered = name.lower()
        if lowered == b"x-team-key" or (lowered == b"authorization" and value.strip()):
            return True
    return False


class AdminHost:
    """ASGI middleware: on an admin host, a request with no key of its own is the admin's (see the module doc)."""

    def __init__(self, app: ASGIApp, settings: object, hosts: Iterable[str] | None = None) -> None:
        self.app = app
        self.settings = settings
        self.hosts = frozenset(hosts) if hosts is not None else admin_hosts(os.environ)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket") and self.hosts:
            headers = list(scope.get("headers") or ())
            host = next((value.decode("latin-1") for name, value in headers if name.lower() == b"host"), "")
            if is_admin_host(host, self.hosts) and not has_own_key(headers):
                record = by_role(self.settings, "admin")  # type: ignore[arg-type]
                if record is not None:
                    headers.append((b"authorization", ("Bearer " + record.key).encode("latin-1")))
                    scope = {**scope, "headers": headers}
        await self.app(scope, receive, send)
