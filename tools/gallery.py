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
    def relative_name(self) -> str:
        return f"{self.root.name}/{self.path.relative_to(self.root).as_posix()}"


def category_of(item: Item) -> str:
    lowered_name = item.relative_name.lower()
    for name, words in CATEGORIES:
        if any(word in lowered_name for word in words):
            return name
    return "Other"


def scan(roots: list[Path]) -> list[Item]:
    items = []
    for root in roots:
        for path in sorted(root.rglob("*")):
            extension = path.suffix.lower()
            if extension in IMAGES:
                items.append(Item(path, root, "image"))
            elif extension in VIDEOS:
                items.append(Item(path, root, "video"))
    return items


def render(items: list[Item]) -> str:
    groups: dict[str, list[Item]] = {}
    for item in items:
        groups.setdefault(category_of(item), []).append(item)
    order = [name for name, _ in CATEGORIES] + ["Other"]
    nav = "".join(
        f'<a href="#{html.escape(name)}">{html.escape(name)} ({len(groups[name])})</a>' for name in order if name in groups
    )
    body = []
    for category in order:
        if category not in groups:
            continue
        cards = []
        for item in groups[category]:
            file_url = "/f/" + html.escape(item.relative_name)
            caption = f"<figcaption>{html.escape(item.path.name)}</figcaption>"
            media = (
                f'<video src="{file_url}" controls preload="metadata"></video>'
                if item.kind == "video"
                else f'<a href="{file_url}" target="_blank"><img src="{file_url}" loading="lazy"></a>'
            )
            cards.append(f"<figure class='{item.kind}'>{media}{caption}</figure>")
        body.append(
            f"<section id='{html.escape(category)}'><h2>{html.escape(category)}</h2>"
            f"<div class='grid'>{''.join(cards)}</div></section>"
        )
    css = ("body{background:#111;color:#ddd;font:15px system-ui;margin:0}nav{position:sticky;top:0;background:#000;padding:10px;display:flex;gap:14px;flex-wrap:wrap}"
           "nav a{color:#f90;text-decoration:none}h1,h2{margin:16px}.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(320px,1fr));gap:12px;padding:0 16px}"
           "figure{margin:0;background:#1b1b1b;padding:8px;border-radius:8px}img,video{width:100%;border-radius:4px}figcaption{font-size:12px;color:#999;padding-top:4px;word-break:break-all}")
    return f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>Arena gallery</title><style>{css}</style><h1>Arena gallery ({len(items)} files)</h1><nav>{nav}</nav>{''.join(body)}"


def parse_byte_range(header: str | None, total_bytes: int) -> tuple[int, int] | None:
    """`Range: bytes=start-end` -> inclusive (start, end); None when absent or not a byte range."""
    if not header or not header.startswith("bytes="):
        return None
    first, _, last = header[6:].partition("-")
    start = int(first) if first else 0
    end = int(last) if last else total_bytes - 1
    return start, end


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

            root_name, _, rest = unquote(self.path[3:]).partition("/")
            root = self.roots.get(root_name)
            target = (root / rest).resolve() if root else None
            if target and target.is_file() and root.resolve() in target.parents:
                import mimetypes

                return self._send(200, mimetypes.guess_type(target.name)[0] or "application/octet-stream", target.read_bytes())
        self._send(404, "text/plain", b"not found")

    def _send(self, status, content_type, data):
        total_bytes = len(data)
        byte_range = parse_byte_range(self.headers.get("Range"), total_bytes) if status == 200 else None
        if byte_range is not None:
            start, end = byte_range
            data = data[start : end + 1]
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{start + len(data) - 1}/{total_bytes}")
        else:
            self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def log_message(self, *args):
        pass


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("dirs", nargs="*")
    parser.add_argument("--serve", type=int, default=8099)
    parser.add_argument("--host", default="0.0.0.0")
    args = parser.parse_args()
    directories = [Path(directory) for directory in args.dirs] or [
        Path(__file__).resolve().parent.parent / "docs" / "e2e",
        Path("/opt/cursor/artifacts"),
    ]
    Handler.roots = {directory.name or "root": directory for directory in directories if directory.is_dir()}
    socketserver.ThreadingTCPServer.allow_reuse_address = True
    with socketserver.ThreadingTCPServer((args.host, args.serve), Handler) as server:
        print(f"gallery on http://{args.host}:{args.serve}/  dirs={list(Handler.roots)}")
        server.serve_forever()


if __name__ == "__main__":
    main()
