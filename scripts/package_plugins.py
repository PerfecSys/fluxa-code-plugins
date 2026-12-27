#!/usr/bin/env python3
"""The extensions as people install them: dist/<id>-<version>.zip, for Fluxa Code's
Settings → Extensions → Install from a .zip — the extension's folder, without its tests.

The Bíblia's goes with its database packed (data/biblia.sqlite.xz, from
scripts/build_bible_data.py --pack), never the unpacked one of development.

    python3 scripts/package_plugins.py              # every extension
    python3 scripts/package_plugins.py bancos biblia
"""

import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLUGINS = ROOT / "plugins"
LEFT_OUT = {"biblia.sqlite"}  # the development copy: the .xz goes instead
NEEDED = {"biblia": "data/biblia.sqlite.xz"}


def version(plugin: str) -> str:
    return json.loads((PLUGINS / plugin / "plugin.json").read_text(encoding="utf-8"))["version"]


def package(plugin: str) -> Path:
    folder = PLUGINS / plugin
    needed = NEEDED.get(plugin)
    if needed and not (folder / needed).is_file():
        sys.exit(f"{plugin}: {needed} is missing (python3 scripts/build_bible_data.py --download --pack)")
    out = ROOT / "dist" / f"{plugin}-{version(plugin)}.zip"
    out.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(folder.rglob("*")):
            rel = path.relative_to(folder)
            if (path.is_dir() or "__pycache__" in rel.parts or path.name.startswith("test_")
                    or path.name in LEFT_OUT):
                continue
            zf.write(path, f"{plugin}/{rel.as_posix()}")
    return out


if __name__ == "__main__":
    for plugin in sys.argv[1:] or sorted(p.name for p in PLUGINS.iterdir() if (p / "plugin.json").is_file()):
        print(f"✓ {package(plugin).relative_to(ROOT)}")
