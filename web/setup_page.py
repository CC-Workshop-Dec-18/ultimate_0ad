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
from urllib.parse import quote
from dataclasses import dataclass

from fastapi import APIRouter
from fastapi.responses import HTMLResponse, PlainTextResponse

from web.app_context import TEMPLATES, AppContext

GITHUB_ORG = "https://github.com/CC-Workshop-Dec-18"
REPO = f"{GITHUB_ORG}/ultimate_0ad"
SITE = "https://arena.gameplan-science.com"
SLACK_HOME = "https://ccworkshopdec18.slack.com"
INTRO = ("Today you'll play 0 A.D., a real-time strategy game, as a team. Your team writes the plan; your team's Claude "
         "Code agent turns it into the bot that plays. Step 1: type your name. The site puts you on a team at random "
         "(teams stay even). Then set up your tools.")
SETUP_PROMPT = ('I\'m {name}, on team {team} in the 0 A.D. Arena workshop. First write ME.md at the repo root: copy ME.example.md '
                'and fill in my name and my team\'s row from docs/LINKS.md. Then read CLAUDE.md and docs/roles/README.md. Check my setup: that '
                'you\'re inside the repo, that herdr works (test "$HERDR_ENV" = 1), and that you can reach '
                f'{SITE}/api/data/schema (User-Agent: arena-client). Then tell me in 5 lines what my team does each round '
                'and what you can help me with as Scout, Analyst or Writer.')
TEAM_PLACEHOLDER = "<your team>"
NAME_PLACEHOLDER = "<your name>"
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
        qr = html.escape("/api/qr?format=png&data=" + quote(invite_url, safe=""))  # /api/qr makes it for anyone: the invite is allowed
        return (f'<div class="su-with-qr"><p>Join the workshop Slack: <a href="{link}" target="_blank" rel="noopener">{link}</a>. Then open your team\'s '
                f'channel, {CHANNEL_LINK_HTML}.</p>'
                f'<figure class="su-qr"><img src="{qr}" alt="QR code of the Slack invite" width="112" height="112" loading="lazy">'
                '<figcaption>On your phone? Scan to join Slack.</figcaption></figure></div>')
    return ('<p>Join the workshop Slack (ask the organiser for the invite link), then open your team\'s channel, '
            f'{CHANNEL_LINK_HTML}.</p>')


TEAM_PLACEHOLDER_HTML = '<span class="su-team-slug">&lt;your team&gt;</span>'
# Your team's channel, linked once step 1 has put you on a team (setup.js sets the href to the channel's own link).
CHANNEL_LINK_HTML = (f'<a class="su-channel su-channel-link" href="{SLACK_HOME}" target="_blank" rel="noopener">'
                     f'<b>#team-{TEAM_PLACEHOLDER_HTML}</b></a>')


def linear_body(invite_url: str) -> str:
    if invite_url:
        link = html.escape(invite_url)
        return (f'<p>Join the workshop Linear: <a href="{link}" target="_blank" rel="noopener">{link}</a>. Then open your team\'s '
                'project. Your team\'s project has 3 issues, one per role; each round you add a sub-issue to yours '
                '(<b>R2 Scout: …</b>). Your Claude Code knows how.</p>')
    return ("<p>Ask the organiser for the Linear invite, then open your team's project. Your team's project has 3 issues, "
            "one per role; each round you add a sub-issue to yours (<b>R2 Scout: …</b>). Your Claude Code knows how.</p>")


def steps(invite_url: str = "", linear_invite: str = "") -> tuple[Step, ...]:
    """The steps (Mason, Dec 18): your name first (the site puts you on a team), then Slack, Linear, GitHub,
    Claude Code, herdr, the repo, and last a first message in your team's Slack channel. Once you're on a team,
    every later step shows your team's own links (setup.js). Pure."""
    return (
        Step("join", "Your name: the site puts you on a team",
             "<p>Type your name and press <b>Join</b>. The site puts you on a team at random, keeping the teams even.<br>"
             "That's your team for the whole tournament.</p>",
             check="✓ A big <b>You're on …</b> box shows your team, with its Slack channel and Linear project.",
             extra_html=('<p class="su-closed" id="su-closed" role="status" hidden>The organiser hasn\'t opened the tournament yet; '
                         'do the other steps. This step unlocks by itself once it opens.</p>'
                         '<form class="su-join" id="su-join" autocomplete="off" novalidate>'
                         '<label for="su-name">Your name</label>'
                         '<div class="su-join-row"><input id="su-name" maxlength="24" placeholder="e.g. Ana" spellcheck="false" '
                         'autocapitalize="words" enterkeyhint="go">'
                         '<button type="submit" class="acc big-button" id="su-go">Join</button></div>'
                         '<p class="su-error" id="su-error" role="alert" hidden></p></form>'
                         '<div class="su-same" id="su-same" role="alertdialog" aria-labelledby="su-same-text" hidden>'
                         '<p id="su-same-text"></p><div class="su-same-buttons">'
                         '<button type="button" class="acc" id="su-same-yes">Yes, that\'s me</button>'
                         '<button type="button" id="su-same-no">No, I\'m someone else</button></div></div>'
                         '<p class="su-find-row"><button type="button" class="su-linkish" id="su-find-open" aria-expanded="false">'
                         'Already joined? Find yourself</button></p>'
                         '<section class="su-find" id="su-find" hidden aria-label="Find yourself"><p class="k">Click your name to '
                         'pick up where you left off in this browser.</p><div id="su-find-list"></div></section>'
                         '<section class="su-onteam" id="su-onteam" hidden aria-live="polite">'
                         '<h3 class="su-onteam-title">You\'re on <span id="su-team-name"></span></h3>'
                         '<p class="su-onteam-who" id="su-onteam-who"></p>'
                         '<ul class="su-links"><li>Slack: <a id="su-team-channel" href="#" target="_blank" rel="noopener"></a></li>'
                         '<li>Linear: <a id="su-team-linear" href="https://linear.app" target="_blank" rel="noopener"></a></li></ul></section>')),
        Step("slack", "Slack", slack_body(invite_url), check="✓ You can post in your team's channel."),
        Step("linear", "Join Linear (where your team logs its findings)", linear_body(linear_invite),
             check="✓ Linear opens the workshop, and "
                   '<a class="su-linear-project" href="https://linear.app" target="_blank" rel="noopener">your team\'s project</a> '
                   "opens (it links straight to it once step 1 has put you on a team)."),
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
        Step("repo", "GitHub and the repo",
             f'<p>The workshop on GitHub: <a href="{GITHUB_ORG}" target="_blank" rel="noopener">{GITHUB_ORG}</a>; the repo: '
             f'<a href="{REPO}" target="_blank" rel="noopener">{REPO}</a>.</p>'
             '<p>The repo is public: no invite needed. Sign in only if you want to open pull requests.</p>'
             '<p><b>1.</b> Sign in at <a href="https://github.com" target="_blank" rel="noopener">github.com</a>, or make a free '
             'account there (optional if you use the zip).</p>'
             f'<p><b>2.</b> Get the repo. <b>No git?</b> Download <a href="{REPO}/archive/refs/heads/main.zip">the zip</a> and unzip it '
             '(the folder is called <code>ultimate_0ad-main</code>). <b>With git:</b></p>',
             (Command(f"git clone {REPO}"),),
             "<p><b>3.</b> Go into that folder, run <code>herdr</code>, then <code>claude</code> in its pane.</p>",
             check="✓ Claude Code is open inside the repo folder (<code>ls</code> or <code>dir</code> lists <code>CLAUDE.md</code>)."),
        Step("hello", "Say hi in your team's Slack channel",
             "<p>Open your team's channel and post a first message, so your team knows you're here.</p>",
             check=f'✓ Your message shows in <b class="su-channel">#team-{TEAM_PLACEHOLDER_HTML}</b>.',
             extra_html=('<p class="su-hello-wait" id="su-hello-wait">Join a team first (step 1): this button opens its channel.</p>'
                         '<div class="su-hello" id="su-hello" hidden>'
                         '<p><a class="acc big-button su-slack-button" id="su-slack-open" href="#" target="_blank" rel="noopener">Open #team-…</a></p>'
                         '<div class="su-code"><span class="su-code-label">Suggested message</span><pre><code id="su-hello-text"></code></pre>'
                         '<button type="button" class="su-copy" aria-label="Copy">Copy</button></div></div>')),
    )


READY_HTML = ('<section class="su-ready card" id="su-ready" hidden aria-labelledby="su-ready-title">'
              '<h2 id="su-ready-title">You\'re ready <span id="su-ready-team"></span></h2>'
              '<p>Paste this into Claude Code (inside the repo folder):</p>'
              f'<div class="su-code"><span class="su-code-label">Setup prompt</span><pre><code id="su-prompt">'
              f'{html.escape(SETUP_PROMPT.format(team=TEAM_PLACEHOLDER, name=NAME_PLACEHOLDER))}</code></pre>'
              '<button type="button" class="su-copy" aria-label="Copy">Copy</button></div>'
              '<p class="su-check">✓ Claude answers with your team and the three roles: Scout, Analyst and Writer.</p>'
              '<ul class="su-links"><li><a id="su-ready-team-page" href="/tournaments">Your team page</a></li>'
              '<li><a href="/tournaments">The tournament</a></li><li><a href="/docs">Docs for agents</a></li>'
              f'<li><a href="{REPO}/tree/main/docs/agent-architecture" target="_blank" rel="noopener">How the agents '
              'fit together (docs/agent-architecture on GitHub)</a></li></ul>'
              '<p class="k">Stuck? Ask the people around you, or use <a href="/report">Report a bug</a>.</p></section>')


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
    return template.replace("<!--setup-steps-->", body, 1).replace("<!--setup-ready-->", READY_HTML, 1)


# ---- Markdown, for agents --------------------------------------------------------------------------


def html_to_markdown(fragment: str) -> str:
    """The few tags the steps use, as Markdown. Pure."""
    fragment = re.sub(r"<figure\b.*?</figure>", "", fragment, flags=re.S)  # page-only (the QR code)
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
             f"The page: {SITE}/setup. {INTRO} Joining needs the tournament open (the organiser opens it before the "
             "workshop); until then do the other steps.", ""]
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
              SETUP_PROMPT.format(team=TEAM_PLACEHOLDER, name=NAME_PLACEHOLDER), "```", "",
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
