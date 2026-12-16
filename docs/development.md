# The extensions: development

*Leia em [português](development.pt-BR.md).*

## Development

Fluxa Code's repository (`fluxa-code`) goes beside this one, or `FLUXA_CODE` says where: the extensions
run inside it, in the tests as in the editor.

```bash
uv sync --group dev
uv run python -m pytest plugins -q          # each extension's tests
uv run python -m pytest tests/e2e -q        # in the editor, in a real browser
uv run python ../fluxa-code/scripts/check_i18n.py plugins   # every message in both languages
cd ../fluxa-code && CE_BUILTIN_PLUGINS_DIR=../fluxa-code-plugins/plugins uv run python desktop.py --server-only
```

The tests' Claude Code and Codex are stand-ins (`plugins/claude-code/test_fake_claude.py`,
`plugins/codex/test_fake_codex.py`): they don't spend your plan. The browser tests need Playwright's
Chromium once (`uv run python -m playwright install chromium`).

The Bible's database is not in git: `python3 scripts/build_bible_data.py --download --pack` builds it
from its open sources (`data/biblia.sqlite` for development, the `.xz` for the `.zip`). The libraries
come in by Python, no npm: `scripts/vendor_book_libs.py` (ProseMirror, markdown-it),
`vendor_book_fonts.py` (the documents' fonts), `vendor_reading_fonts.py` (the reading mode's) and
`vendor_sql_libs.py` (sql-formatter). `scripts/package_plugins.py [id…]` makes the `.zip` in `dist/`.

From a clone of this repository, beside Fluxa Code's: `../fluxa-code/scripts/install_plugin.sh bancos`.

## Publishing a version of an extension

1. The version in its `plugin.json` (and `fluxaCode`/`requires`, if it now needs newer ones), committed.
2. `git tag -a bancos-v1.0.1 -m "Bancos 1.0.1"` and `git push origin bancos-v1.0.1` — the tag must
   match that extension's version, or the run stops.
3. *Actions → Release* builds its `.zip` (the Bible's with its database, from the open sources),
   checks that Fluxa Code loads it, and leaves a **draft** release with it and its SHA-256, published
   by hand.
