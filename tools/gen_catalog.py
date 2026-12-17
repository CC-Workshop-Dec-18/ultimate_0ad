#!/usr/bin/env python3
"""Regenerate arena/catalog.json from a 0 A.D. public.zip (or an unpacked public mod dir).

    python3 tools/gen_catalog.py ~/.local/opt/0ad-r28/squashfs-root/usr/data/mods/public/public.zip
"""
from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from arena.catalog import CATALOG_PATH, catalog_from_templates  # noqa: E402
from arena.templates import civ_trainers  # noqa: E402

PREFIX = "simulation/templates/"


def template_names(src: Path) -> set[str]:
    if src.is_file():
        files = zipfile.ZipFile(src).namelist()
    else:
        files = [str(p.relative_to(src)) for p in src.rglob("*.xml")]
    return {f[len(PREFIX):-4] for f in files if f.startswith(PREFIX) and f.endswith(".xml")}


def template_loader(src: Path):
    """`load(name) -> xml text | None` over the zip or an unpacked mod dir."""
    archive = zipfile.ZipFile(src) if src.is_file() else None
    members = set(archive.namelist()) if archive else set()

    def load(name: str) -> str | None:
        member = f"{PREFIX}{name}.xml"
        if archive is not None:
            return archive.read(member).decode("utf-8") if member in members else None
        path = src / member
        return path.read_text("utf-8") if path.is_file() else None

    return load


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    src = Path(sys.argv[1]).expanduser()
    names = template_names(src)
    load = template_loader(src)
    cache: dict = {}
    civs = sorted({name.split("/")[1] for name in names if name.startswith("structures/") and name.endswith("/civil_centre")})
    cat = catalog_from_templates(names, trainers_by_civ={civ: civ_trainers(civ, load, cache) for civ in civs})
    CATALOG_PATH.write_text(json.dumps(cat, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {CATALOG_PATH}: {len(cat['civs'])} civs, {len(cat['units'])} unit kinds")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
