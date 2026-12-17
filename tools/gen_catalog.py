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

PREFIX = "simulation/templates/"


def template_names(src: Path) -> set[str]:
    if src.is_file():
        files = zipfile.ZipFile(src).namelist()
    else:
        files = [str(p.relative_to(src)) for p in src.rglob("*.xml")]
    return {f[len(PREFIX):-4] for f in files if f.startswith(PREFIX) and f.endswith(".xml")}


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    cat = catalog_from_templates(template_names(Path(sys.argv[1]).expanduser()))
    CATALOG_PATH.write_text(json.dumps(cat, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {CATALOG_PATH}: {len(cat['civs'])} civs, {len(cat['units'])} unit kinds")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
