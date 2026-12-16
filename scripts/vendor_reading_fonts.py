#!/usr/bin/env python3
"""Vendors the fonts of the Leitura plugin (the reading mode for dyslexia) — no npm, no node.

  plugins/leitura/assets/fonts/   <slug>-latin-<weight>-<style>.woff2, their @font-face in
                                  reading-fonts.css, each one's license

Fontsource's static builds, latin subset only (Portuguese and the rest of the Latin alphabet).

    python3 scripts/vendor_reading_fonts.py
"""

import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FONTS_DIR = ROOT / "plugins" / "leitura" / "assets" / "fonts"
CSS = FONTS_DIR / "reading-fonts.css"
CDN = "https://cdn.jsdelivr.net"

# family → (Fontsource package, pinned version, its CSS files: weight, "-italic" for italic)
FONTS = {
    "Atkinson Hyperlegible": ("atkinson-hyperlegible", "5.3.0", ["400", "400-italic", "700", "700-italic"]),
    "Lexend": ("lexend", "5.3.0", ["400", "700"]),
    "OpenDyslexic": ("opendyslexic", "5.3.0", ["400", "400-italic", "700", "700-italic"]),
}
SUBSETS = ("latin",)
LICENSES = {"OFL-1.1": "OFL", "Apache-2.0": "Apache", "Bitstream Vera": "Bitstream"}

HEADER = """\
/* The reading mode's fonts (plugins/leitura), static weights from Fontsource, latin subset:

     Atkinson Hyperlegible   the Braille Institute's, drawn so similar letters tell apart
     Lexend                  spaced for reading ease
     OpenDyslexic            weighted bottoms, for those who prefer it

   Licenses beside each one (*.txt). scripts/vendor_reading_fonts.py vendors them. */"""

BLOCK = re.compile(r"/\* ([\w-]+) \*/\n@font-face \{.*?\n\}", re.S)
SRC = re.compile(r"\n  src: url\(\./files/([\w-]+\.woff2)\)[^;]*;")


def fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "fluxa-code-vendor"})
    with urllib.request.urlopen(req, timeout=60) as res:
        return res.read()


def vendor_font(family: str, slug: str, version: str, css_files: list[str]) -> list[str]:
    base = f"{CDN}/npm/@fontsource/{slug}@{version}"
    for old in FONTS_DIR.glob(f"{slug}-*.woff2"):
        old.unlink()
    blocks = []
    for css_file in css_files:
        for match in BLOCK.finditer(fetch(f"{base}/{css_file}.css").decode("utf-8")):
            name, block = match.group(1), match.group(0)
            if not re.fullmatch(rf"{slug}-({'|'.join(SUBSETS)})-\d+-(normal|italic)", name):
                continue
            src = SRC.search(block)
            print(f"  {src.group(1)}")
            (FONTS_DIR / src.group(1)).write_bytes(fetch(f"{base}/files/{src.group(1)}"))
            blocks.append(block.replace(src.group(0), f"\n  src: url(./{src.group(1)}) format('woff2');"))
    license_type = json.loads(fetch(f"{base}/metadata.json"))["license"]["type"]
    license_file = f"{LICENSES.get(license_type, license_type.replace(' ', ''))}-{family.replace(' ', '')}.txt"
    (FONTS_DIR / license_file).write_bytes(fetch(f"{base}/LICENSE"))
    print(f"  {license_file}")
    return blocks


if __name__ == "__main__":
    FONTS_DIR.mkdir(parents=True, exist_ok=True)
    blocks = []
    for family, (slug, version, css_files) in FONTS.items():
        print(f"{family} ({slug}@{version}):")
        blocks += vendor_font(family, slug, version, css_files)
    CSS.write_text(HEADER + "\n\n" + "\n\n".join(blocks) + "\n", encoding="utf-8")
    print("ok")
    sys.exit(0)
