"""The 'Join our Slack' invite on /join and each team view (ARENA_SLACK_INVITE_URL).

Pure helpers: the setting is read once (web/config.py) and each page is filled once per app, so a
request only returns bytes. With no invite URL the pages are served untouched.
"""

from __future__ import annotations

import html
from collections.abc import Mapping
from urllib.parse import urlsplit

SLACK_INVITE_MARK = "<!--slack-invite-->"


def slack_invite_url(environ: Mapping[str, str]) -> str:
    """ARENA_SLACK_INVITE_URL when it is an http(s) link, else '' (nothing shown)."""
    raw = environ.get("ARENA_SLACK_INVITE_URL", "").strip()
    parts = urlsplit(raw)
    return raw if parts.scheme in ("http", "https") and parts.netloc else ""


def slack_invite_html(url: str) -> str:
    """The invite block: a clear button and the link itself, so it can be copied too. '' without a URL."""
    if not url:
        return ""
    href = html.escape(url, quote=True)
    shown = html.escape(url.split("://", 1)[-1])
    return (f'<p class="slack-invite"><a class="slack-invite-button" href="{href}" target="_blank" rel="noopener">Join our Slack</a>'
            f'<span class="slack-invite-note">New to the workshop Slack? Join first, then open your team\'s channel: '
            f'<a href="{href}" target="_blank" rel="noopener">{shown}</a></span></p>')


def fill_slack_invite(template: str, url: str) -> str:
    """The page with its invite mark replaced by the block (removed when there is no URL)."""
    return template.replace(SLACK_INVITE_MARK, slack_invite_html(url), 1)
