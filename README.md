# Fluxa Code — the free extensions

*Leia em [português](README.pt-BR.md).*

The extensions of [Fluxa Code](https://github.com/PerfecSys/fluxa-code) that anyone can use. The editor
comes without them: each person installs the ones they want, each in its own version.

| Extension | Id | What it brings |
|---|---|---|
| Documents | `documentos` | any `.md` as a word-processor page, with the spell checker; `.docx` in and out |
| Reading | `leitura` | a reading mode for dyslexia in any `.md` (needs Documents) |
| Bible | `biblia` | open translations, the Hebrew and Greek interlinear, cross references, study notes |
| Databases | `bancos` | Oracle, PostgreSQL, MySQL/MariaDB, SQL Server and SQLite |
| Claude Code | `claude-code` | your own Claude Code, in the panel on the right |
| Codex | `codex` | your own Codex, beside it |
| LM Studio | `lm-studio` | a local model in LM Studio |

![A Markdown document in the visual editor](docs/screenshots/document.png)

## Installing

Each version of an extension is a [release of this repository](https://github.com/PerfecSys/fluxa-code-plugins/releases), with its `.zip`: download it and,
in Fluxa Code, *Settings → Extensions → Install from a .zip*; then close and open the editor.

In a company with Fluxa Enterprise, each person installs them in *Settings → Extensions → Available*,
with their user at the Portal.

## The assistants

Claude Code and Codex are **your own**: the editor has no API key and uses your installation, your
login and your plan. Reading inside the project runs on its own; editing and running commands ask, with
the diff or the command in front of you.

Each extension in detail: [docs/extensions.md](docs/extensions.md).

## License

Apache License 2.0 ([LICENSE](LICENSE), [NOTICE](NOTICE)); the works of third parties they carry:
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
