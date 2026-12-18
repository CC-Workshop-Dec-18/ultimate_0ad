"""The landing page at / (FLOW-2): what the Arena is, how a round works, how to get connected, the roles.

Pure: the template's Slack step is filled from ARENA_SLACK_INVITE_URL once, when the router is made,
so a request only returns bytes. Without an invite URL the step says to ask the organiser.
"""

from __future__ import annotations

import html

LANDING_SLACK_MARK = "<!--landing-slack-->"


def slack_step_html(invite_url: str) -> str:
    """The body of the 'Slack' step: the invite button and the link to copy, or a plain fallback."""
    if not invite_url:
        return ('<p class="land-cmd-none">Ask the organiser for the Slack invite. Once in, open your '
                "team's channel, <code>#team-&lt;nation&gt;</code>.</p>")
    href = html.escape(invite_url, quote=True)
    return (f'<div class="land-cmd"><a class="land-go" href="{href}" target="_blank" rel="noopener">Join our Slack</a></div>'
            f'<div class="land-cmd"><code class="land-code">{html.escape(invite_url)}</code>'
            f'<button type="button" class="land-copy" data-copy="{href}">Copy</button></div>')


def fill_landing(template: str, invite_url: str) -> str:
    """The landing template with its Slack step filled in."""
    return template.replace(LANDING_SLACK_MARK, slack_step_html(invite_url), 1)
