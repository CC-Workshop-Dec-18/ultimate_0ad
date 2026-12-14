"""Build and serve a categorized gallery of screenshots and screen recordings.

    python3 tools/gallery.py --serve 8099 [dir ...]

Scans the given directories (default: docs/e2e and /opt/cursor/artifacts), copies nothing, and
serves an index page grouped by category. Bind 0.0.0.0 so it is reachable over a tailnet.
"""
from __future__ import annotations

import argparse
import html
import http.server
import socketserver
from dataclasses import dataclass
from functools import partial
from pathlib import Path

IMAGES = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
VIDEOS = {".mp4", ".webm"}
CATEGORIES = (
    ("E2E walkthrough", ("e2e", "walkthrough", "docs/e2e")),
    ("Match control and rounds", ("admin", "round", "countdown", "speed", "error", "m2-", "m3-", "m4-")),
    ("Fog and visibility", ("fog", "blocked", "rejected", "hq-")),
    ("Map, zoom and iso UI", ("map", "zoom", "iso", "ui", "killfeed", "spectator", "team")),
    ("History and stats", ("history", "season", "stats")),
    ("Demos", ("demo", "game", "highlight")),
)


@dataclass(frozen=True)
class Item:
    path: Path
    root: Path
    kind: str

    @property
    def rel(self) -> str:
        return f"{self.root.name}/{self.path.relative_to(self.root).as_posix()}"


def category_of(item: Item) -> str:
    key = item.rel.lower()
    for name, words in CATEGORIES:
        if any(w in key for w in words):
            return name
    return "Other"


def scan(roots: list[Path]) -> list[Item]:
    items = []
    for root in roots:
        for p in sorted(root.rglob("*")):
            ext = p.suffix.lower()
            if ext in IMAGES:
                items.append(Item(p, root, "image"))
            elif ext in VIDEOS:
                items.append(Item(p, root, "video"))
    return items


def render(items: list[Item]) -> str:
    groups: dict[str, list[Item]] = {}
    for it in items:
        groups.setdefault(category_of(it), []).append(it)
    order = [n for n, _ in CATEGORIES] + ["Other"]
    nav = "".join(f'<a href="#{html.escape(n)}">{html.escape(n)} ({len(groups[n])})</a>' for n in order if n in groups)
    body = []
    for n in order:
        if n not in groups:
            continue
        cards = []
        for it in groups[n]:
            src = "/f/" + html.escape(it.rel)
            cap = f"<figcaption>{html.escape(it.path.name)}</figcaption>"
            media = (
                f'<video src="{src}" controls preload="metadata"></video>'
                if it.kind == "video"
                else f'<a href="{src}" target="_blank"><img src="{src}" loading="lazy"></a>'
            )
            cards.append(f"<figure class='{it.kind}'>{media}{cap}</figure>")
        body.append(f"<section id='{html.escape(n)}'><h2>{html.escape(n)}</h2><div class='grid'>{''.join(cards)}</div></section>")
    css = ("body{background:#111;color:#ddd;font:15px system-ui;margin:0}nav{position:sticky;top:0;background:#000;padding:10px;display:flex;gap:14px;flex-wrap:wrap}"
           "nav a{color:#f90;text-decoration:none}h1,h2{margin:16px}.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(320px,1fr));gap:12px;padding:0 16px}"
           "figure{margin:0;background:#1b1b1b;padding:8px;border-radius:8px}img,video{width:100%;border-radius:4px}figcaption{font-size:12px;color:#999;padding-top:4px;word-break:break-all}")
    return f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>Arena gallery</title><style>{css}</style><h1>Arena gallery ({len(items)} files)</h1><nav>{nav}</nav>{''.join(body)}"


class Handler(http.server.BaseHTTPRequestHandler):
    roots: dict[str, Path] = {}

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            data = render(scan(list(self.roots.values()))).encode()
            return self._send(200, "text/html; charset=utf-8", data)
        if self.path.startswith("/f/"):
            from urllib.parse import unquote

            root, _, rest = unquote(self.path[3:]).partition("/")
            base = self.roots.get(root)
            target = (base / rest).resolve() if base else None
            if target and target.is_file() and base.resolve() in target.parents:
                import mimetypes

                return self._send(200, mimetypes.guess_type(target.name)[0] or "application/octet-stream", target.read_bytes())
        self._send(404, "text/plain", b"not found")

    def _send(self, code, ctype, data):
        total = len(data)
        rng = self.headers.get("Range")
        if code == 200 and rng and rng.startswith("bytes="):
            lo, _, hi = rng[6:].partition("-")
            start = int(lo) if lo else 0
            end = int(hi) if hi else total - 1
            data = data[start : end + 1]
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{start + len(data) - 1}/{total}")
        else:
            self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def log_message(self, *a):
        pass


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("dirs", nargs="*")
    ap.add_argument("--serve", type=int, default=8099)
    ap.add_argument("--host", default="0.0.0.0")
    a = ap.parse_args()
    dirs = [Path(d) for d in a.dirs] or [Path(__file__).resolve().parent.parent / "docs" / "e2e", Path("/opt/cursor/artifacts")]
    Handler.roots = {d.name or "root": d for d in dirs if d.is_dir()}
    socketserver.ThreadingTCPServer.allow_reuse_address = True
    with socketserver.ThreadingTCPServer((a.host, a.serve), Handler) as srv:
        print(f"gallery on http://{a.host}:{a.serve}/  dirs={list(Handler.roots)}")
        srv.serve_forever()


if __name__ == "__main__":
    main()
