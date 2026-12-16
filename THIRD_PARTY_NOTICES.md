# Third-party notices

These extensions are under the Apache License 2.0 (`LICENSE`). They carry the works below, each
under its own license; the license texts that come with them stay beside them. The Python
packages they use are Fluxa Code's (its `THIRD_PARTY_NOTICES.md`): they run in its process.

## Libraries

| Component | Version | License | Where |
|---|---|---|---|
| [ProseMirror](https://prosemirror.net/), prosemirror-markdown, prosemirror-tables, [markdown-it](https://github.com/markdown-it/markdown-it) and their dependencies | see `lib/VERSIONS.txt` | MIT | `plugins/documentos/assets/prosemirror/` |
| [sql-formatter](https://github.com/sql-formatter-org/sql-formatter), [nearley](https://github.com/kach/nearley) | 15.9.0, 2.20.1 | MIT | `plugins/bancos/assets/sql-formatter/` |

## Fonts

From [Fontsource](https://fontsource.org/) 5.3.0. Each license text sits beside the fonts.

| Fonts | License | Where |
|---|---|---|
| Caveat, Courier Prime, EB Garamond, Gloria Hallelujah, Gochi Hand, Indie Flower, Kalam, Literata, Patrick Hand, Reenie Beanie, Shadows Into Light | SIL Open Font License 1.1 | `plugins/documentos/assets/fonts/` |
| Special Elite | Apache License 2.0 | `plugins/documentos/assets/fonts/` |
| Atkinson Hyperlegible, Lexend, OpenDyslexic | SIL Open Font License 1.1 | `plugins/leitura/assets/fonts/` |

## Bible texts (the Bíblia extension)

`scripts/build_bible_data.py` builds the extension's database from these sources. The packages
carry it, and the extension shows each source's attribution.

| Source | License |
|---|---|
| Berean Standard Bible and its translation tables (berean.bible) | Public domain |
| World English Bible, King James Version (1769) | Public domain |
| unfoldingWord Literal Text, unfoldingWord Simplified Text (unfoldingword.org) | CC BY-SA 4.0 |
| Unlocked Literal Bible in Brazilian Portuguese (Door43) | CC BY-SA 4.0 |
| Bíblia Livre (2018), Diego Santos, Mario Sérgio and Marco Teles | CC BY 4.0 |
| Strong's Hebrew and Greek dictionaries (Open Scriptures) | CC BY-SA |
| Cross references (openbible.info) | CC BY |
| unfoldingWord translationNotes, translationQuestions and translationWords, in English and Brazilian Portuguese | CC BY-SA 4.0 |

The texts under CC BY-SA stay under that license, whatever the license of the code around
them.
