"""Printable QR cards for the workshop: one JOIN card for the door, plus admin and spectator.

    python3 tools/qr_cards.py [--keys web/.local-keys.json] [--base https://arena.gameplan-science.com]
                              [--out ~/.cache/arena-ops/cards.html] [--per-slot]

Each person joins a nation-team on `/join` (their name + a team with room, or "anywhere") and sees
the team key there, so one public JOIN card replaces the 8 team cards. `--per-slot` adds the old
per-nation team cards (key `ccworkshop_<slug>_<PIN>` + team page QR) after the JOIN card.

Reads the web key file ({"teams": {slug: key}, "spectator": key, "admin": key}; default
$ARENA_KEYS_FILE, else web/.local-keys.json) and writes one self-contained HTML page (inline SVG
QR codes, print CSS, US Letter, 4 cards per sheet). Open it in a browser and print, or "Save as PDF".

The output holds the admin key: it is written mode 600 outside the repo. Never commit it.
"""
from __future__ import annotations

import argparse
import html
import io
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path

import segno

DEFAULT_BASE = "https://arena.gameplan-science.com"
DEFAULT_OUT = Path.home() / ".cache" / "arena-ops" / "cards.html"
REPO = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Card:
    role: str  # "join" | "team" | "spectator" | "admin"
    title: str
    color: str
    key: str
    url: str


def default_keys_file() -> Path:
    env = os.environ.get("ARENA_KEYS_FILE", "").strip()
    return Path(env) if env else REPO / "web" / ".local-keys.json"


def team_roster() -> dict[str, tuple[str, str]]:
    """slug -> (display name, colour) from web.config, if it imports."""
    sys.path.insert(0, str(REPO))
    try:
        from web.config import TEAM_DEFS
    except Exception:  # noqa: BLE001 - optional nicety; cards still render from slugs
        return {}
    finally:
        sys.path.pop(0)
    return {team.slug: (team.name, team.color) for team in TEAM_DEFS}


def join_card(base: str) -> Card:
    """The public card for the door: no key on it, only the /join URL."""
    return Card("join", "Join the Arena", "#D9561F", "", f"{base.rstrip('/')}/join")


def build_join_cards(data: dict, base: str, roster: dict[str, tuple[str, str]], per_slot: bool = False) -> list[Card]:
    """JOIN card, then (with `per_slot`) one card per nation, then spectator and admin."""
    cards = build_cards(data, base, roster)
    team_cards = [card for card in cards if card.role == "team"] if per_slot else []
    secret_cards = [card for card in cards if card.role != "team"]
    return [join_card(base), *team_cards, *secret_cards]


def build_cards(data: dict, base: str, roster: dict[str, tuple[str, str]]) -> list[Card]:
    """The old per-slot set: one card per nation key, then spectator and admin."""
    base = base.rstrip("/")
    teams = data.get("teams") or {}
    if not isinstance(teams, dict) or not teams:
        raise ValueError("key file has no 'teams' mapping")
    cards = []
    for slug, key in teams.items():
        name, color = roster.get(slug, (slug.replace("_", " ").title(), "#555555"))
        cards.append(Card("team", name, color, str(key), f"{base}/t/{key}"))
    for role, path, title in (("spectator", "spectator", "Spectator"), ("admin", "admin", "Admin")):
        key = data.get(role)
        if key:
            cards.append(Card(role, title, "#B00020", str(key), f"{base}/{path}/{key}"))
    return cards


def qr_svg(data: str) -> str:
    buf = io.BytesIO()
    # omitsize -> viewBox only, so CSS sets the printed size.
    segno.make(data, error="m").save(buf, kind="svg", scale=1, border=2, xmldecl=False,
                                     omitsize=True, svgclass="qr", dark="#000000", light="#FFFFFF")
    return buf.getvalue().decode()


def escape_html(text: str) -> str:
    return html.escape(text, quote=True)


def card_html(card: Card, base: str) -> str:
    host = base.split("://", 1)[-1].rstrip("/")
    if card.role == "join":
        return f"""
  <section class="card join" style="--c:{escape_html(card.color)}">
    <header><h2>{escape_html(card.title)}</h2><span class="host">{escape_html(host)}</span></header>
    <div class="body">
      {qr_svg(card.url)}
      <div class="key big">{escape_html(host)}/join</div>
      <ol class="steps">
        <li><b>Scan</b> the code (everyone joins on their own phone).</li>
        <li><b>Enter your name</b> and pick a nation with room, or <b>Put me anywhere</b>.</li>
        <li><b>Copy your team key</b>, join your Slack channel, and paste the prompt it shows into Claude Code. Watch the projector!</li>
      </ol>
    </div>
  </section>"""
    if card.role == "team":
        steps = f"""
      <ol class="steps">
        <li><b>Scan</b> the code. It opens your team page.</li>
        <li><b>Tell Claude Code:</b> “Our 0 A.D. Arena team page is {escape_html(card.url)} — read it and write our <code>strategy.py</code>.”</li>
        <li><b>Submit</b>: Claude Code uploads it with one <code>curl</code> (or paste it on your team page). Watch the projector!</li>
      </ol>"""
        return f"""
  <section class="card team" style="--c:{escape_html(card.color)}">
    <header><span class="swatch"></span><h2>{escape_html(card.title)}</h2><span class="host">{escape_html(host)}</span></header>
    <div class="body">
      {qr_svg(card.url)}
      <div class="keylabel">Team key</div>
      <div class="key big">{escape_html(card.key)}</div>
      {steps}
    </div>
  </section>"""
    role_description = ("Full map, every team. For the projector only."
            if card.role == "spectator" else
            "Round control: open round, start, pause, restart. Mason only.")
    return f"""
  <section class="card secret">
    <div class="ribbon">DO NOT SHARE</div>
    <header><h2>{escape_html(card.title)}</h2><span class="host">{escape_html(host)}</span></header>
    <div class="body">
      {qr_svg(card.url)}
      <div class="keylabel">{escape_html(card.title)} key</div>
      <div class="key">{escape_html(card.key)}</div>
      <p class="what">{escape_html(role_description)}</p>
      <div class="ribbon bottom">DO NOT SHARE</div>
    </div>
  </section>"""


CSS = """
@page { size: letter; margin: 0.4in; }
* { box-sizing: border-box; }
body { font-family: system-ui, -apple-system, "Segoe UI", sans-serif; margin: 0; color: #111; }
.sheet { display: grid; grid-template-columns: 1fr 1fr; gap: 0.25in; }
.card { border: 2px dashed #999; border-radius: 10px; height: 4.85in; overflow: hidden;
        break-inside: avoid; page-break-inside: avoid; display: flex; flex-direction: column; }
.card header { display: flex; align-items: center; gap: 8px; padding: 8px 12px; color: #fff;
               background: var(--c, #333); -webkit-print-color-adjust: exact; print-color-adjust: exact; }
.card header h2 { margin: 0; font-size: 22pt; flex: 1; }
.card header .host { font-size: 8pt; opacity: 0.9; }
.swatch { width: 18px; height: 18px; border-radius: 50%; background: #fff; border: 3px solid rgba(0,0,0,.25); }
.body { padding: 6px 14px; text-align: center; flex: 1; display: flex; flex-direction: column; align-items: center; }
svg.qr { width: 2in; height: 2in; }
.keylabel { font-size: 8pt; text-transform: uppercase; letter-spacing: 0.1em; color: #555; margin-top: 2px; }
.key { font-family: "DejaVu Sans Mono", Menlo, Consolas, monospace; font-size: 11pt; font-weight: 700;
       word-break: break-all; padding: 3px 8px; border: 1px solid #ccc; border-radius: 6px; background: #f4f4f4;
       -webkit-print-color-adjust: exact; print-color-adjust: exact; }
.key.big { font-size: 20pt; padding: 4px 10px; }
.steps { text-align: left; font-size: 10pt; margin: 10px 0 0; padding-left: 1.3em; line-height: 1.3; }
.steps li { margin-bottom: 3px; }
.steps code { font-size: 8.5pt; }
.secret { border: 3px solid #B00020; }
.secret header { background: #222; }
.ribbon { background: #B00020; color: #fff; font-weight: 800; letter-spacing: 0.2em; font-size: 14pt;
          text-align: center; padding: 4px; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
.ribbon.bottom { margin-top: auto; width: 100%; border-radius: 4px; }
.what { font-size: 10pt; margin: 8px 0; }
.note { font-size: 10pt; color: #555; margin: 0 0 0.2in; }
@media print { .note { display: none; } }
"""


def render(cards: list[Card], base: str) -> str:
    body = "\n".join(card_html(c, base) for c in cards)
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>Arena workshop cards</title>
<meta name="robots" content="noindex">
<style>{CSS}</style></head>
<body>
<p class="note">{len(cards)} cards. Print on US Letter at 100% scale (4 per sheet), cut on the dashed lines.
The JOIN card goes at the door. The last cards (red, DO NOT SHARE) are for Mason only.</p>
<main class="sheet">{body}
</main>
</body></html>
"""


def write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    file_descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(file_descriptor, "w", encoding="utf-8") as output_file:
        output_file.write(text)
    os.chmod(path, 0o600)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--keys", type=Path, default=default_keys_file())
    parser.add_argument("--base", default=os.environ.get("ARENA_PUBLIC_URL", DEFAULT_BASE))
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--per-slot", action="store_true",
                        help="also print the old per-nation team cards (key + team page QR) after the JOIN card")
    args = parser.parse_args(argv)

    if not args.keys.exists():
        print(f"qr_cards: no key file at {args.keys}. Start the web app once (python -m web) "
              "or pass --keys / ARENA_KEYS_FILE.", file=sys.stderr)
        return 1
    out = args.out.expanduser().resolve()
    if out.is_relative_to(REPO):
        print(f"qr_cards: refusing to write keys inside the repo ({out}).", file=sys.stderr)
        return 1
    cards = build_join_cards(json.loads(args.keys.read_text()), args.base, team_roster(), per_slot=args.per_slot)
    write_private(out, render(cards, args.base))
    teams = sum(c.role == "team" for c in cards)
    secrets = sum(c.role in ("spectator", "admin") for c in cards)
    print(f"qr_cards: wrote {out} (1 JOIN card + {teams} team cards + {secrets} DO NOT SHARE cards)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
