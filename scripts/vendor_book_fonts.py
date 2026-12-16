#!/usr/bin/env python3
"""Vendors the fonts a passage of a document can take — no npm, no node.

  plugins/documentos/assets/fonts/   <slug>-<subset>-<weight>-<style>.woff2, their
                                     @font-face in book-fonts.css, each one's license

Fontsource's static builds (@fontsource/<slug>, never @fontsource-variable): Chrome
embeds a variable font in a PDF as Type 3, which print shops reject. Only the latin
and latin-ext subsets — enough for Portuguese and the rest of the Latin alphabet.

Literata and EB Garamond came before this script: their blocks in book-fonts.css stay
as they are and only the blocks of the fonts below are written again, so a re-run
replaces them instead of adding copies.

    python3 scripts/vendor_book_fonts.py
"""

import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FONTS_DIR = ROOT / "plugins" / "documentos" / "assets" / "fonts"
CSS = FONTS_DIR / "book-fonts.css"
CDN = "https://cdn.jsdelivr.net"

# family → (Fontsource package, pinned version, its CSS files: weight, "-italic" for italic)
FONTS = {
    "Caveat": ("caveat", "5.3.0", ["400", "700"]),
    "Patrick Hand": ("patrick-hand", "5.3.0", ["400"]),
    "Gochi Hand": ("gochi-hand", "5.3.0", ["400"]),
    "Gloria Hallelujah": ("gloria-hallelujah", "5.3.0", ["400"]),
    "Reenie Beanie": ("reenie-beanie", "5.3.0", ["400"]),
    "Indie Flower": ("indie-flower", "5.3.0", ["400"]),
    "Shadows Into Light": ("shadows-into-light", "5.3.0", ["400"]),
    "Kalam": ("kalam", "5.3.0", ["400", "700"]),
    "Courier Prime": ("courier-prime", "5.3.0", ["400", "400-italic", "700", "700-italic"]),
    "Special Elite": ("special-elite", "5.3.0", ["400"]),
}
SUBSETS = ("latin", "latin-ext")
# metadata.json's license → the prefix of its file (OFL-Literata.txt)
LICENSES = {"OFL-1.1": "OFL", "Apache-2.0": "Apache"}

HEADER = """\
/* Book fonts, static weights from Fontsource, latin + latin-ext — the fonts a book's PDF embeds:

     Literata, EB Garamond                        text
     Caveat, Patrick Hand, Gochi Hand, Gloria Hallelujah, Reenie Beanie,
     Indie Flower, Shadows Into Light, Kalam      handwriting
     Courier Prime, Special Elite                 typewriter

   SIL OFL (OFL-*.txt), except Special Elite: Apache 2.0 (Apache-SpecialElite.txt).
   scripts/vendor_book_fonts.py vendors all but Literata and EB Garamond.

   Static, not variable: Chrome embeds variable fonts in PDFs as Type 3, which print shops reject. */"""

# /* caveat-latin-400-normal */ + its @font-face { … }
BLOCK = re.compile(r"/\* ([\w-]+) \*/\n@font-face \{.*?\n\}", re.S)
FAMILY = re.compile(r"font-family: '([^']+)'")
SRC = re.compile(r"\n  src: url\(\./files/([\w-]+\.woff2)\)[^;]*;")


def fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "fluxa-code-vendor"})
    with urllib.request.urlopen(req, timeout=60) as res:
        return res.read()


def vendor_font(family: str, slug: str, version: str, css_files: list[str]) -> list[str]:
    """Downloads the font's woff2 files and license → its @font-face blocks, src made local."""
    base = f"{CDN}/npm/@fontsource/{slug}@{version}"
    for old in FONTS_DIR.glob(f"{slug}-*.woff2"):  # a weight dropped from FONTS goes too
        old.unlink()
    blocks = []
    for css_file in css_files:
        for match in BLOCK.finditer(fetch(f"{base}/{css_file}.css").decode("utf-8")):
            name, block = match.group(1), match.group(0)
            if not re.fullmatch(rf"{slug}-({'|'.join(SUBSETS)})-\d+-(normal|italic)", name):
                continue  # vietnamese, cyrillic, devanagari…
            src = SRC.search(block)
            print(f"  {src.group(1)}")
            (FONTS_DIR / src.group(1)).write_bytes(fetch(f"{base}/files/{src.group(1)}"))
            blocks.append(block.replace(src.group(0), f"\n  src: url(./{src.group(1)}) format('woff2');"))
    license_type = json.loads(fetch(f"{base}/metadata.json"))["license"]["type"]
    license_file = f"{LICENSES[license_type]}-{family.replace(' ', '')}.txt"
    (FONTS_DIR / license_file).write_bytes(fetch(f"{base}/LICENSE"))
    print(f"  {license_file}")
    return blocks


if __name__ == "__main__":
    # the blocks of the fonts this script doesn't vendor (Literata, EB Garamond) stay
    kept = [m.group(0) for m in BLOCK.finditer(CSS.read_text(encoding="utf-8"))
            if FAMILY.search(m.group(0)).group(1) not in FONTS]
    blocks = []
    for family, (slug, version, css_files) in FONTS.items():
        print(f"{family} ({slug}@{version}):")
        blocks += vendor_font(family, slug, version, css_files)
    CSS.write_text(HEADER + "\n\n" + "\n\n".join(kept + blocks) + "\n", encoding="utf-8")
    print("ok")
    sys.exit(0)
