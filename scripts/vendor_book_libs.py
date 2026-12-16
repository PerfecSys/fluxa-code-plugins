#!/usr/bin/env python3
"""Vendors the documents' libraries — no npm, no node.

  plugins/documentos/assets/prosemirror/  ProseMirror + prosemirror-markdown + prosemirror-tables
                                          + markdown-it (the visual editor)

(The spell checker's pt-BR dictionary is Fluxa Code's: its scripts/vendor_dictionaries.py.)

Each package comes from jsDelivr as a ready ES module (`/npm/<pkg>@<ver>/+esm`).
Their imports point at other jsDelivr URLs; this script downloads those too,
pins ONE version per package (ProseMirror breaks if two copies of
prosemirror-model load) and rewrites every import to the local file. The app
then loads plain ES modules, like the rest of the frontend.

    python3 scripts/vendor_book_libs.py
"""

import re
import shutil
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCUMENTOS_ASSETS = ROOT / "plugins" / "documentos" / "assets"
CDN = "https://cdn.jsdelivr.net"

# Pinned versions — every package, dependencies included, so a re-run is
# reproducible (a package missing here takes the version jsDelivr asks for).
PINS = {
    "prosemirror-model": "1.25.12",
    "prosemirror-state": "1.4.4",
    "prosemirror-view": "1.42.6",
    "prosemirror-transform": "1.12.2",
    "prosemirror-commands": "1.7.2",
    "prosemirror-keymap": "1.2.3",
    "prosemirror-history": "1.5.1",
    "prosemirror-inputrules": "1.5.1",
    "prosemirror-schema-list": "1.5.1",
    "prosemirror-dropcursor": "1.8.4",
    "prosemirror-gapcursor": "1.4.1",
    "prosemirror-markdown": "1.13.8",
    "prosemirror-tables": "1.8.5",
    "markdown-it": "14.3.3",
    "markdown-it-footnote": "4.0.0",
    "markdown-it-container": "4.0.0",
    # dependencies of the above
    "orderedmap": "2.1.1",
    "rope-sequence": "1.3.4",
    "w3c-keyname": "2.2.8",
    "entities": "4.5.0",
    "linkify-it": "5.0.2",
    "mdurl": "2.1.0",
    "punycode.js": "2.3.1",
    "uc.micro": "2.1.0",
}

# The one module the Documentos plugin imports (plugins/documentos/*.js).
ENTRY = """\
// The visual editor's libraries, vendored by scripts/vendor_book_libs.py (see lib/VERSIONS.txt).
export * as model from "./lib/prosemirror-model.js";
export * as state from "./lib/prosemirror-state.js";
export * as view from "./lib/prosemirror-view.js";
export * as transform from "./lib/prosemirror-transform.js";
export * as commands from "./lib/prosemirror-commands.js";
export * as history from "./lib/prosemirror-history.js";
export * as inputrules from "./lib/prosemirror-inputrules.js";
export * as schemaList from "./lib/prosemirror-schema-list.js";
export * as markdown from "./lib/prosemirror-markdown.js";
export { keymap } from "./lib/prosemirror-keymap.js";
export { dropCursor } from "./lib/prosemirror-dropcursor.js";
export { gapCursor } from "./lib/prosemirror-gapcursor.js";
export * as tables from "./lib/prosemirror-tables.js";
export { default as markdownit } from "./lib/markdown-it.js";
export { default as markdownitFootnote } from "./lib/markdown-it-footnote.js";
export { default as markdownitContainer } from "./lib/markdown-it-container.js";
"""

NPM_URL = re.compile(r'"/npm/((?:@[^/@"]+/)?[^/@"]+)@([^/"]+)(/[^"]*)?"')


def fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "fluxa-code-vendor"})
    with urllib.request.urlopen(req, timeout=60) as res:
        return res.read()


def local_name(package: str, subpath: str) -> str:
    """prosemirror-model + /+esm → prosemirror-model.js; entities + /lib/x.js/+esm → entities__lib_x.js"""
    name = package.replace("@", "").replace("/", "__").removesuffix(".js")
    sub = subpath.removesuffix("/+esm").strip("/")
    if sub:
        name += "__" + re.sub(r"[^A-Za-z0-9]+", "_", sub.removesuffix(".js"))
    return f"{name}.js"


def vendor_prosemirror() -> None:
    out = DOCUMENTOS_ASSETS / "prosemirror"
    lib = out / "lib"
    shutil.rmtree(lib, ignore_errors=True)
    lib.mkdir(parents=True)

    versions: dict[str, str] = dict(PINS)
    queue = [(pkg, "/+esm") for pkg in PINS if pkg.startswith(("prosemirror-", "markdown-it"))]
    done: set[tuple[str, str]] = set()
    while queue:
        package, subpath = queue.pop()
        if (package, subpath) in done:
            continue
        done.add((package, subpath))
        version = versions[package]
        url = f"{CDN}/npm/{package}@{version}{subpath}"
        print(f"  {package}@{version}{subpath}")
        code = fetch(url).decode("utf-8")

        def rewrite(match: re.Match) -> str:
            dep, dep_version, dep_sub = match.group(1), match.group(2), match.group(3) or "/+esm"
            versions.setdefault(dep, dep_version)  # first seen wins unless pinned
            queue.append((dep, dep_sub))
            return f'"./{local_name(dep, dep_sub)}"'

        code = NPM_URL.sub(rewrite, code)
        code = re.sub(r"\n//# sourceMappingURL=\S+\s*$", "\n", code)
        (lib / local_name(package, subpath)).write_text(code, encoding="utf-8")

    (out / "prosemirror.js").write_text(ENTRY, encoding="utf-8")
    css = []
    for package, path in (("prosemirror-view", "style/prosemirror.css"), ("prosemirror-gapcursor", "style/gapcursor.css"),
                          ("prosemirror-tables", "style/tables.css")):
        css.append(fetch(f"{CDN}/npm/{package}@{versions[package]}/{path}").decode("utf-8"))
    (out / "prosemirror.css").write_text("\n".join(css), encoding="utf-8")
    (lib / "VERSIONS.txt").write_text(
        "From jsDelivr (+esm builds), all MIT-licensed:\n"
        + "".join(f"  {p}@{v}\n" for p, v in sorted(versions.items())), encoding="utf-8")


if __name__ == "__main__":
    print("ProseMirror:")
    vendor_prosemirror()
    print("ok")
    sys.exit(0)
