#!/usr/bin/env python3
"""Vendors the SQL formatter of the Bancos plugin — no npm, no node.

  plugins/bancos/assets/sql-formatter/   sql-formatter (MIT) and nearley, its parser

Both come from jsDelivr as ready ES modules (`/npm/<pkg>@<ver>/+esm`); the formatter's
import of nearley is rewritten to the local file, so the plugin loads plain ES modules.

    python3 scripts/vendor_sql_libs.py
"""

import re
import shutil
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "plugins" / "bancos" / "assets" / "sql-formatter"
CDN = "https://cdn.jsdelivr.net"

SQL_FORMATTER = "15.9.0"
NEARLEY = "2.20.1"


def fetch(url: str) -> str:
    with urllib.request.urlopen(url, timeout=60) as res:
        return res.read().decode("utf-8")


def main() -> None:
    formatter = fetch(f"{CDN}/npm/sql-formatter@{SQL_FORMATTER}/+esm")
    nearley = fetch(f"{CDN}/npm/nearley@{NEARLEY}/+esm")

    formatter = formatter.replace(f'"/npm/nearley@{NEARLEY}/+esm"', '"./nearley.js"')
    for name, code in (("sql-formatter.js", formatter), ("nearley.js", nearley)):
        left = re.findall(r'(?:from|import)\s*"(/npm/[^"]+)"', code)
        if left:
            raise SystemExit(f"{name} still imports from jsDelivr: {left}")

    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    (OUT / "sql-formatter.js").write_text(formatter, encoding="utf-8")
    (OUT / "nearley.js").write_text(nearley, encoding="utf-8")
    (OUT / "VERSIONS.txt").write_text(
        f"sql-formatter {SQL_FORMATTER} (MIT) — https://github.com/sql-formatter-org/sql-formatter\n"
        f"nearley {NEARLEY} (MIT) — https://github.com/kach/nearley\n"
        "Vendored by scripts/vendor_sql_libs.py from jsDelivr's +esm builds.\n",
        encoding="utf-8")
    for f in sorted(OUT.iterdir()):
        print(f"{f.relative_to(ROOT)}  {f.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
