"""The landing page at / (FLOW-2): what the Arena is, how a round works, how to get connected, the roles.

'Get connected' is the /setup page's own steps (web.setup_page.steps): the same titles, words, commands and links,
in the same order, so the two pages can't disagree. Joining happens on /setup, so step 1 links there.

Pure: the steps are filled in once, when the router is made (Slack invite from ARENA_SLACK_INVITE_URL, Linear invite
from ARENA_LINEAR_INVITE_URL), so a request only returns bytes. Without an invite the step says to ask the organiser.
"""

from __future__ import annotations

import html

from web.setup_page import SITE, SYSTEM_NAMES, Command, Step, steps

LANDING_CONNECT_MARK = "<!--landing-connect-->"
SETUP_START_HTML = (f'<p class="land-start"><a class="land-big" href="/setup">Start here: '
                    f'{html.escape(SITE.removeprefix("https://"))}/setup</a></p>')
# Page-only extras per step (the setup page's own extras are its join form and buttons, which need setup.js).
STEP_LINKS = {
    "join": '<div class="land-cmd"><a class="land-go" href="/setup#step-join">Type your name on the setup page</a></div>',
}


def systems_label(command: Command) -> str:
    """'Mac / Linux', 'Windows · PowerShell', or '' when a command runs everywhere. Pure."""
    if len(command.systems) == len(SYSTEM_NAMES):
        return command.label
    names = " / ".join(SYSTEM_NAMES[system] for system in command.systems)
    return f"{names} · {command.label}" if command.label else names


def command_html(command: Command) -> str:
    text = html.escape(command.text)
    label = systems_label(command)
    label_html = f'<span class="land-cmd-os">{html.escape(label)}</span>' if label else ""
    return (f'<div class="land-cmd">{label_html}<code class="land-code">{text}</code>'
            f'<button type="button" class="land-copy" data-copy="{html.escape(command.text, quote=True)}">Copy</button></div>')


def step_html(number: int, step: Step) -> str:
    commands = "".join(command_html(command) for command in step.commands)
    return (f'<li class="land-step tool-{step.slug}" id="land-step-{step.slug}"><h3><span class="land-step-n">{number}</span>'
            f'{html.escape(step.title)}</h3>{step.body}{STEP_LINKS.get(step.slug, "")}{commands}{step.after}</li>')


def connect_html(invite_url: str = "", linear_invite: str = "") -> str:
    """'Get connected': the Start-here button, then /setup's steps, numbered the same. Pure."""
    items = "".join(step_html(number, step) for number, step in enumerate(steps(invite_url, linear_invite), 1))
    return f'{SETUP_START_HTML}<ol class="land-steps">{items}</ol>'


def fill_landing(template: str, invite_url: str = "", linear_invite: str = "") -> str:
    """The landing template with 'Get connected' filled in. Pure."""
    return template.replace(LANDING_CONNECT_MARK, connect_html(invite_url, linear_invite), 1)
