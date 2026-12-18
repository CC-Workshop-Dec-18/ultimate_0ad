"""/setup (Mason, Dec 18; ~/.cache/arena-work/SETUP-PAGE.md): what a person on a laptop follows, top to bottom, to
get ready.
Mac / Windows / Linux tabs; every command has a Copy button; every step a "✓ You should see …" check.

One source, two renderings: `STEPS` below is turned into the page (`setup_html`) and into Markdown for agents
(`setup_markdown`, GET /api/setup.md). Slide 1's order: Slack, GitHub, Claude Code, herdr, the repo, then your name
and your table's team (/setup?team=rome, or the short link /rome, preselects it) and the "You're ready" box. The Slack invite comes from ARENA_SLACK_INVITE_URL (never in the repo);
without it the step says to ask the organiser. Works before any tournament exists: only step 1 needs one, and the
browser fills in the team (setup.js) from what /join remembered."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass

from fastapi import APIRouter
from fastapi.responses import HTMLResponse, PlainTextResponse

from web.app_context import TEMPLATES, AppContext
from web.team_registry import TEAM_ORDER

REPO = "https://github.com/CC-Workshop-Dec-18/ultimate_0ad"
SITE = "https://arena.gameplan-science.com"
TEAM_SLUGS = TEAM_ORDER  # count-off order: 1 Rome, 2 Athens, … 8 Britain
SETUP_PROMPT = ('I\'m on team {team} in the 0 A.D. Arena workshop. Read CLAUDE.md and docs/roles/README.md. Check my setup: that '
                'you\'re inside the repo, that herdr works (test "$HERDR_ENV" = 1), and that you can reach '
                f'{SITE}/api/data/schema (User-Agent: arena-client). Then tell me in 5 lines what my team does each round '
                'and what you can help me with as Scout, Analyst or Writer.')
TEAM_PLACEHOLDER = "<your team>"
# Every link to another site the page may carry (a test checks it); the Slack invite's host is added when set.
EXTERNAL_HOSTS = ("arena.gameplan-science.com", "github.com", "claude.ai", "herdr.dev", "app.slack.com", "join.slack.com",
                  "ccworkshopdec18.slack.com", "linear.app")
OS_ALL = ("mac", "windows", "linux")


@dataclass(frozen=True)
class Command:
    """A command for some systems (`systems`), shown in a code block with a Copy button."""
    text: str
    systems: tuple[str, ...] = OS_ALL
    label: str = ""


@dataclass(frozen=True)
class Step:
    slug: str
    title: str
    body: str  # HTML, simple: <p>, <a>, <b>, <code>; Markdown is derived from it
    commands: tuple[Command, ...] = ()
    after: str = ""  # HTML after the commands
    check: str = ""  # "✓ You should see …"
    extra_html: str = ""  # page-only parts (buttons the browser fills); left out of the Markdown


def slack_body(invite_url: str) -> str:
    if invite_url:
        link = html.escape(invite_url)
        return (f'<p>Join the workshop Slack: <a href="{link}" target="_blank" rel="noopener">{link}</a>. Then open your team\'s '
                f'channel, <b class="su-channel">#team-{TEAM_PLACEHOLDER_HTML}</b>.</p>')
    return ('<p>Join the workshop Slack (ask the organiser for the invite link), then open your team\'s channel, '
            f'<b class="su-channel">#team-{TEAM_PLACEHOLDER_HTML}</b>.</p>')


TEAM_PLACEHOLDER_HTML = '<span class="su-team-slug">&lt;your team&gt;</span>'


def linear_body(invite_url: str) -> str:
    if invite_url:
        link = html.escape(invite_url)
        return (f'<p>Join the workshop Linear: <a href="{link}" target="_blank" rel="noopener">{link}</a>. Your team logs its '
                'findings there, one issue per role per round.</p>')
    return "<p>Ask the organiser for the Linear invite. Your team logs its findings there, one issue per role per round.</p>"


def steps(invite_url: str = "", linear_invite: str = "") -> tuple[Step, ...]:
    """The six steps, in slide 1's order; joining the team for your count-off number is the last. Pure."""
    team_buttons = "".join(f'<button type="button" class="su-team" data-team="{slug}" data-number="{number}" aria-pressed="false">'
                           f'{number} · {slug.capitalize()}</button>' for number, slug in enumerate(TEAM_SLUGS, start=1))
    return (
        Step("slack", "Slack", slack_body(invite_url), check="✓ You can post in your team's channel."),
        Step("linear", "Join Linear (where your team logs its findings)", linear_body(linear_invite),
             check="✓ Linear opens the workshop. Once you've joined your team (the last step), "
                   '<a class="su-linear-project" href="https://linear.app" target="_blank" rel="noopener">your team\'s project</a> is there.'),
        Step("github", "GitHub",
             '<p>Sign in at <a href="https://github.com" target="_blank" rel="noopener">github.com</a>, or make a free account there. '
             'Optional if you use the zip in step 6.</p>',
             check="✓ github.com shows your account picture, top right."),
        Step("claude", "Claude Code",
             "<p>Install it in a terminal (Mac: Terminal; Windows: PowerShell; Linux: your terminal).</p>",
             (Command("curl -fsSL https://claude.ai/install.sh | bash", ("mac", "linux")),
              Command("irm https://claude.ai/install.ps1 | iex", ("windows",), "PowerShell")),
             '<p>Or use the desktop app: <a href="https://claude.ai/download" target="_blank" rel="noopener">claude.ai/download</a>. '
             'Then run <code>claude</code> and sign in.</p>',
             check='✓ Type <b>hi</b>: it answers.'),
        Step("herdr", "herdr (several agents side by side)", "<p>Install it in a terminal.</p>",
             (Command("curl -fsSL https://herdr.dev/install.sh | sh", ("mac", "linux")),
              Command("irm https://herdr.dev/install.ps1 | iex", ("windows",), "PowerShell")),
             '<p class="su-os-note" data-os="windows">herdr on Windows is newer. If it fails, skip it: you only need it for '
             'the multi-agent setups.</p>',
             check="✓ <code>herdr --version</code> prints a version."),
        Step("repo", "The repo",
             f'<p><b>No git?</b> Download <a href="{REPO}/archive/refs/heads/main.zip">the zip</a> and unzip it '
             '(the folder is called <code>ultimate_0ad-main</code>). <b>With git:</b></p>',
             (Command(f"git clone {REPO}"),),
             "<p>Go into that folder, run <code>herdr</code>, then <code>claude</code> in its pane.</p>",
             check="✓ Claude Code is open inside the repo folder (<code>ls</code> or <code>dir</code> lists <code>CLAUDE.md</code>)."),
        Step("join", "Your name and your team",
             "<p>Your team is your number from the count-off: 1 is Rome, 2 Athens, and so on. Type your name, click your number, press <b>Join</b>.</p>",
             check="✓ The <b>You're ready</b> box shows your team, with the setup prompt to paste into Claude Code.",
             extra_html=('<form class="su-join" id="su-join" autocomplete="off" novalidate>'
                         '<label for="su-name">Your name</label>'
                         '<input id="su-name" maxlength="24" placeholder="e.g. Ana" spellcheck="false" autocapitalize="words" enterkeyhint="go">'
                         f'<div class="su-teams" id="su-teams" role="group" aria-label="Your number from the count-off">{team_buttons}</div>'
                         '<p class="su-error" id="su-error" role="alert" hidden></p>'
                         '<button type="submit" class="acc big-button" id="su-go">Join</button></form>'
                         '<section class="su-ready" id="su-ready" hidden aria-labelledby="su-ready-title">'
                         '<h3 id="su-ready-title">You\'re ready <span id="su-ready-team"></span></h3>'
                         '<p>Paste this into Claude Code (inside the repo folder):</p>'
                         f'<div class="su-code"><span class="su-code-label">Setup prompt</span><pre><code id="su-prompt">'
                         f'{html.escape(SETUP_PROMPT.format(team=TEAM_PLACEHOLDER))}</code></pre>'
                         '<button type="button" class="su-copy" aria-label="Copy">Copy</button></div>'
                         '<p class="su-check">✓ Claude answers with your team and the three roles: Scout, Analyst and Writer.</p>'
                         '<ul class="su-links"><li><a id="su-team-page" href="/tournaments">Your team page</a></li>'
                         '<li><a href="/tournaments">The tournament</a></li><li><a href="/docs">Docs for agents</a></li>'
                         f'<li><a href="{REPO}/tree/main/docs/agent-architecture" target="_blank" rel="noopener">How the agents '
                         'fit together (docs/agent-architecture on GitHub)</a></li></ul>'
                         '<p class="k">Stuck? Ask your table, or use <a href="/report">Report a bug</a>.</p></section>')),
    )


# ---- the page --------------------------------------------------------------------------------------


def command_html(command: Command) -> str:
    systems = " ".join(command.systems)
    label = f'<span class="su-code-label">{html.escape(command.label)}</span>' if command.label else ""
    return (f'<div class="su-code" data-os="{systems}">{label}<pre><code>{html.escape(command.text)}</code></pre>'
            f'<button type="button" class="su-copy" aria-label="Copy">Copy</button></div>')


def step_html(number: int, total: int, step: Step) -> str:
    commands = "".join(command_html(c) for c in step.commands)
    check = f'<p class="su-check">{step.check}</p>' if step.check else ""
    return (f'<li class="su-step card" id="step-{step.slug}" data-step="{step.slug}"><div class="su-head">'
            f'<span class="su-n" aria-hidden="true">{number}</span><h2>{html.escape(step.title)} <span class="k">step {number} of {total}</span></h2>'
            f'<label class="su-done"><input type="checkbox" data-done="{step.slug}"> Done</label></div>'
            f'{step.body}{step.extra_html}{commands}{step.after}{check}</li>')


def setup_html(template: str, invite_url: str = "", linear_invite: str = "") -> str:
    """The setup template with its steps filled in. Pure."""
    all_steps = steps(invite_url, linear_invite)
    body = "".join(step_html(n, len(all_steps), step) for n, step in enumerate(all_steps, 1))
    return template.replace("<!--setup-steps-->", body, 1)


# ---- Markdown, for agents --------------------------------------------------------------------------


def html_to_markdown(fragment: str) -> str:
    """The few tags the steps use, as Markdown. Pure."""
    text = re.sub(r'<a [^>]*href="([^"]+)"[^>]*>(.*?)</a>', lambda m: f"[{m.group(2)}]({html.unescape(m.group(1))})", fragment)
    text = re.sub(r"</?b[^>]*>", "**", text)
    text = re.sub(r"</?code>", "`", text)
    text = re.sub(r"<li>", "- ", text)
    text = re.sub(r"</(p|li)>", "\n", text)
    text = re.sub(r"<[^>]+>", "", text)
    return html.unescape(text).strip()


SYSTEM_NAMES = {"mac": "Mac", "windows": "Windows", "linux": "Linux"}


def setup_markdown(invite_url: str = "", linear_invite: str = "") -> str:
    """The same steps as Markdown (GET /api/setup.md). Pure."""
    all_steps = steps(invite_url, linear_invite)
    lines = [f"# Arena setup: {len(all_steps)} steps", "",
             f"The page: {SITE}/setup. Do steps 1–6 now. Your team comes from the count-off after the break; then do the last step. The last step joins your team "
             f"({SITE}/<team>, e.g. {SITE}/rome, opens this page at that step with the team chosen).", ""]
    for number, step in enumerate(all_steps, 1):
        lines += [f"## {number}. {step.title}", "", html_to_markdown(step.body), ""]
        for command in step.commands:
            systems = "all" if command.systems == OS_ALL else " / ".join(SYSTEM_NAMES[s] for s in command.systems)
            lines += [f"{command.label or 'Run'} ({systems}):", "", "```" + ("powershell" if command.systems == ("windows",) else "bash" if command.label != "Setup prompt" else "text"),
                      command.text, "```", ""]
        if step.after:
            lines += [html_to_markdown(step.after), ""]
        if step.check:
            lines += [html_to_markdown(step.check), ""]
    lines += ["## You're ready", "", "Paste this into Claude Code, inside the repo folder (your team in it):", "", "```text",
              SETUP_PROMPT.format(team=TEAM_PLACEHOLDER), "```", "",
              "Then: your team page, the tournament (/tournaments), Docs for agents (/docs) and "
              f"[docs/agent-architecture]({REPO}/tree/main/docs/agent-architecture). Stuck? Ask your table, or use /report.", ""]
    return "\n".join(lines).rstrip() + "\n"


def external_links(page: str) -> list[str]:
    """Every absolute http(s) link in a page (href or src). Pure."""
    return re.findall(r'(?:href|src)="(https?://[^"]+)"', page)


def setup_router(context: AppContext) -> APIRouter:
    router = APIRouter()
    invite = getattr(context.settings, "slack_invite_url", "") or ""
    linear = getattr(context.settings, "linear_invite_url", "") or ""
    page_html = setup_html((TEMPLATES / "setup.html").read_text(), invite, linear)  # built once: the steps never change at run time
    markdown = setup_markdown(invite, linear)

    @router.get("/setup")
    @router.get("/setup/")
    async def setup_page():
        return HTMLResponse(page_html)

    @router.get("/api/setup.md")
    async def setup_md():
        return PlainTextResponse(markdown, media_type="text/markdown; charset=utf-8")

    return router
