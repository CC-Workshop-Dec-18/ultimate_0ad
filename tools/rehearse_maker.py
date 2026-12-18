"""The tournament maker, end to end, through the admin page (docs/TOURNAMENT.md, section 1).

A real headless engine stack on its own ports, driven by a headless browser on /admin/<key> the way
an organiser would: Set up (2 teams, 2 rounds, 2 + 1 min) → Open doors → Join → Prompts → Start →
Rounds → Finished → Archive (download the zip) → Clear teams → Set up the next tournament. Every step
checks the step bar lights the right step and shows only the buttons that step allows.

    python tools/rehearse_maker.py                          # engine :6012 (M), runner :8176/:8276, web :8076
    python tools/rehearse_maker.py --match-min 2 --review-min 1 --rounds 2

The stack comes from tools/rehearse.py (ops wrappers, private HOME, headless engine, practice lane off).
Screenshots of the maker card at each step go to <dir>/shots. Every process it starts is stopped at
the end. Exit 0 only if every step passed.
"""

from __future__ import annotations

import argparse
import io
import json
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from tools.rehearse import (  # noqa: E402
    Ports, Report, Stack, http_json, install_user_mod, port_is_free, upload_bot, wait_for, wait_for_port, write_env,
)

PORTS = Ports(engine_letter="M", practice_letter="N", publish=8176, admin=8276, web=8076)
FIRST_TEAMS = ("rome", "athens")  # "First 2" on the form
NEXT_TEAMS = ("rome", "athens", "sparta")
# The template bot: strategy.py (general.py before the rename).
BOT = next((path for path in (ROOT / "factions" / "_template" / name for name in ("strategy.py", "general.py")) if path.exists()),
           ROOT / "factions" / "_template" / "strategy.py")


def maker(web: str, admin_key: str) -> dict[str, Any]:
    _, body = http_json("GET", f"{web}/api/admin/tournament/maker", key=admin_key)
    return body or {}


def step_and_buttons(page: Any) -> tuple[str, list[str]]:
    """The lit step's label and the maker buttons shown, as the organiser sees them."""
    current = page.locator(".mk-step.current .mk-step-label").inner_text()
    shown = [b.inner_text().split(" (")[0] for b in page.locator(".mk-actions button").all() if b.is_visible()]
    return current, shown


def wait_step(page: Any, label: str, timeout_s: float) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if page.locator(".mk-step.current .mk-step-label").count() and page.locator(".mk-step.current .mk-step-label").inner_text() == label:
            return True
        page.wait_for_timeout(1000)
    return False


def prompt_and_bot(web: str, admin_key: str, team: str, person: str) -> tuple[bool, str]:
    """What a team and its engineer do: send a prompt; the engineer uploads a bot and reports it ready."""
    status, sent = http_json("POST", f"{web}/api/submit", body={"team": team, "name": person, "prompt": f"Boom and rush, {team}."})
    if status != 200:
        return False, f"prompt {status} {sent}"
    source = BOT.read_bytes() + f"\n# maker rehearsal: {team}\n".encode()
    status, uploaded = upload_bot(web, admin_key, team, source, name=person)
    if status != 200 or (uploaded or {}).get("status") != "accepted":
        return False, f"upload {status} {uploaded}"
    row = {"prompt_id": sent.get("id"), "team": team, "round": sent.get("round") or 1, "status": "ready", "attempts": 1,
           "upload_id": uploaded.get("id") or uploaded.get("upload_id"), "sha": uploaded.get("hash"), "seconds": 42.0, "usd": 0.1}
    status, _ = http_json("POST", f"{web}/api/admin/generations", key=admin_key, body=row)
    return status == 200, f"prompt {sent.get('id')} upload {uploaded.get('hash')}"


def fill_form(page: Any, first: int, rounds: int, match_min: float, review_min: float, team_size: int, *, submit: bool = True) -> None:
    page.click(f".mk-first[data-first='{first}']")
    page.fill("#mk-rounds", str(rounds))
    page.fill("#mk-match", f"{match_min:g}")
    page.fill("#mk-review", f"{review_min:g}")
    page.fill("#mk-size", str(team_size))
    page.check("input[name='mk-empty'][value='starter']")
    if submit:
        page.click("#mk-submit")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dir", default=str(Path.home() / ".cache" / "arena-work" / "admin" / "maker-rehearsal"))
    parser.add_argument("--pyrogenesis", default=str(Path.home() / ".local/opt/0ad-r28/squashfs-root/usr/bin/pyrogenesis"))
    parser.add_argument("--rounds", type=int, default=2)
    parser.add_argument("--match-min", type=float, default=2.0)
    parser.add_argument("--review-min", type=float, default=1.0)
    parser.add_argument("--chromium", default="/usr/bin/chromium")
    args = parser.parse_args(argv)
    from playwright.sync_api import sync_playwright

    base = Path(args.dir)
    if base.exists():
        subprocess.run(["chmod", "-R", "u+w", str(base)], check=False)  # the upload vault is read-only by design
        shutil.rmtree(base)
    home, logs, shots = base / "home", base / "logs", base / "shots"
    logs.mkdir(parents=True)
    shots.mkdir()
    for port in (PORTS.engine, PORTS.publish, PORTS.admin, PORTS.web):
        if not port_is_free(port):
            print(f"port {port} is busy; stop whatever uses it first", file=sys.stderr)
            return 2
    env = write_env(home, PORTS, argparse.Namespace(pyrogenesis=args.pyrogenesis, match_min=args.match_min, review_min=args.review_min, rounds=6))
    install_user_mod(home)
    web = f"http://127.0.0.1:{PORTS.web}"
    report = Report()
    stack = Stack(home, logs)
    try:
        stack.start("engine", ["bash", "ops/bin/run-game.sh", PORTS.engine_letter])
        engine_up = wait_for_port(PORTS.engine, 120)
        stack.start("runner", ["bash", "ops/bin/run-runner.sh", PORTS.engine_letter])
        stack.start("web", ["bash", "ops/bin/run-web.sh"])
        runner_up = wait_for(f"http://127.0.0.1:{PORTS.admin}/status", 90)
        web_up = wait_for(f"{web}/api/health", 90)
        admin_key = str(json.loads(Path(env["ARENA_KEYS_FILE"]).read_text()).get("admin") or "")
        if not report.record("0 stack up (headless engine, runner, web)", engine_up and runner_up and web_up and bool(admin_key),
                             f"engine={engine_up} runner={runner_up} web={web_up}"):
            return 1
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(headless=True, executable_path=args.chromium)
            page = browser.new_page(viewport={"width": 1440, "height": 1000}, accept_downloads=True)
            errors: list[str] = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("dialog", lambda dialog: dialog.accept())  # the confirms: Start, Clear teams
            page.goto(f"{web}/admin/{admin_key}")
            page.wait_for_selector(".mk-step.current", timeout=20000)

            def shot(name: str) -> None:
                page.wait_for_timeout(600)
                page.locator("#maker").screenshot(path=str(shots / f"{name}.png"))

            current, shown = step_and_buttons(page)
            report.record("1 a fresh arena is on Set up, the form open", current == "Set up" and page.is_visible("#mk-form")
                          and shown == ["New tournament", "Clear teams"], f"step={current} buttons={shown}")
            shot("1-setup")

            fill_form(page, 2, args.rounds, args.match_min, args.review_min, 3)
            is_doors = wait_step(page, "Open doors", 15)
            plan = maker(web, admin_key).get("plan") or {}
            current, shown = step_and_buttons(page)
            report.record("2 Set up tournament → Open doors with the plan", is_doors and tuple(plan.get("teams") or ()) == FIRST_TEAMS
                          and plan.get("rounds") == args.rounds and plan.get("match_min") == args.match_min and "Start tournament" in shown
                          and "Show the Join QR" in shown, f"step={current} buttons={shown} plan={plan}")
            first_id = plan.get("id")
            shot("2-doors")
            page.click("#mk-qr")
            page.wait_for_selector("#mk-overlay-img[src]", timeout=10000)
            page.screenshot(path=str(shots / "2b-join-qr.png"))
            page.keyboard.press("Escape")

            joined = [http_json("POST", f"{web}/api/join", body={"name": name, "team": team})[0] for name, team in (("Ada", "rome"), ("Ben", "athens"))]
            is_join = wait_step(page, "Join", 15)
            report.record("3 two people join → Join", is_join and joined == [200, 200], f"joins={joined}")
            shot("3-join")

            is_ok, note = prompt_and_bot(web, admin_key, "rome", "Ada")
            is_prompts = wait_step(page, "Prompts", 15)
            page.wait_for_timeout(5500)  # the engineers' chips poll every 5 s
            chips = page.locator(".mk-chip").all_inner_texts()
            report.record("4 Rome sends a prompt, its bot is ready → Prompts, chips say which team is ready",
                          is_ok and is_prompts and any("Rome" in c and "Ready" in c for c in chips) and any("Athens" in c and "No prompt" in c for c in chips),
                          f"{note}; chips={chips}")
            shot("4-prompts")

            is_ok, note = prompt_and_bot(web, admin_key, "athens", "Ben")
            is_start = wait_step(page, "Start", 15)
            report.record("5 every team ready → Start", is_ok and is_start, note)
            shot("5-start")

            page.click("#mk-start")
            is_rounds = wait_step(page, "Rounds", 30)
            current, shown = step_and_buttons(page)
            report.record("6 Start tournament → Rounds (match 1 plays); no New tournament or Clear mid-tournament",
                          is_rounds and maker(web, admin_key).get("tournament", {}).get("stage") == "match"
                          and "New tournament" not in shown and "Clear teams" not in shown, f"step={current} buttons={shown}")
            shot("6-rounds-match")

            deadline = time.monotonic() + args.rounds * (args.match_min + args.review_min + 3) * 60 + 180
            took_review = False
            while time.monotonic() < deadline:
                state = maker(web, admin_key).get("tournament") or {}
                if state.get("stage") == "review" and not took_review:
                    took_review = True
                    page.wait_for_timeout(5500)
                    shot("7-rounds-review")
                if state.get("stage") == "finished":
                    break
                time.sleep(5)
            is_finished = wait_step(page, "Finished", 20)
            current, shown = step_and_buttons(page)
            finished = maker(web, admin_key)
            report.record(f"7 {args.rounds} rounds play → Finished; Archive, New tournament and Clear shown",
                          is_finished and finished["tournament"].get("revealed_through") == args.rounds
                          and shown == ["New tournament", "Download the archive", "Clear teams"], f"step={current} buttons={shown}")
            shot("8-finished")

            with page.expect_download(timeout=180000) as download_info:
                page.click("#mk-archive")
            download = download_info.value
            data = Path(download.path()).read_bytes()
            names = zipfile.ZipFile(io.BytesIO(data)).namelist()
            rounds_in_zip = sorted({n.split("/")[1] for n in names if "/round-" in n})
            is_clear = wait_step(page, "Clear", 15)
            report.record("8 Download the archive → a zip with every round; step moves to Clear",
                          is_clear and download.suggested_filename == f"arena-{first_id}.zip" and rounds_in_zip == [f"round-{n}" for n in range(1, args.rounds + 1)]
                          and any(n.endswith("round-1/bots.json") for n in names) and any(n.endswith("standings.json") for n in names),
                          f"{download.suggested_filename} {len(data) // 1024} KB, {len(names)} files, rounds={rounds_in_zip}")
            shot("9-archived")

            page.click("#mk-clear")
            is_setup = wait_step(page, "Set up", 15)
            after = maker(web, admin_key)
            report.record("9 Clear teams → people 0, back to Set up", is_setup and after.get("people") == 0 and bool((after.get("plan") or {}).get("cleared_at")),
                          f"people={after.get('people')} cleared_at={(after.get('plan') or {}).get('cleared_at')}")
            shot("10-cleared")

            if page.is_hidden("#mk-form"):
                page.click("#mk-new")
            fill_form(page, 2, 1, 1, 0.5, 4, submit=False)
            page.check("#mk-nations input[value='sparta']")
            page.click("#mk-submit")
            is_doors = wait_step(page, "Open doors", 15)
            plan = maker(web, admin_key).get("plan") or {}
            report.record("10 New tournament for the next group → Open doors with a new plan",
                          is_doors and plan.get("id") != first_id and tuple(plan.get("teams") or ()) == NEXT_TEAMS and plan.get("team_size") == 4,
                          f"plan={plan.get('id')} teams={plan.get('teams')} (first was {first_id})")
            shot("11-next-doors")
            report.record("11 no page errors on the admin page", not errors, "; ".join(errors[:3]))
            browser.close()
    finally:
        stack.stop()
    print(f"\nscreenshots: {shots}")
    failed = [step for step, is_passed, _ in report.steps if not is_passed]
    print(f"{len(report.steps) - len(failed)}/{len(report.steps)} steps passed" + (f"; failed: {failed}" if failed else ""))
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
