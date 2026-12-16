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

## Installing

Each version of an extension is a release of this repository, tagged `<id>-vX.Y.Z` (`bancos-v1.0.0`),
with its `.zip`: download it and, in Fluxa Code, *Settings → Extensions → Install from a .zip*; then
close and open the editor. Its `plugin.json` says which versions of Fluxa Code it works with
(`fluxaCode`) and of the extensions it needs (`requires`): the editor refuses one made for another
version of it, and one whose requirement is missing or too old shows why in *Extensions*.

In a company with Fluxa Enterprise, the IT puts the extensions in the company's Portal, and each person
installs them in *Settings → Extensions → Available*, with their user at the Portal: the editor picks the
version that matches it and installs first what it needs.

From a clone of this repository, beside Fluxa Code's: `../fluxa-code/scripts/install_plugin.sh bancos`.

![A Markdown document in the visual editor](docs/screenshots/document.png)

## Documents

The text stays in Markdown — Claude Code reads it, edits it and shows the diff — and the editor shows
it as a Word page. It is the **Documents** extension (`plugins/documentos`).

- **Visual / Markdown**: every `.md` has both modes in the header; the editor remembers the last one
  for each file. Styles (Ctrl+Alt+1…3 headings, Ctrl+Alt+0 text), Ctrl+B/I, Ctrl+E centres, Ctrl+R
  right-aligns, Ctrl+Enter page break, Ctrl+Alt+F footnote, Shift+Enter line break; `- ` at the start
  becomes a dash, `--` becomes —, quotes become curly. Pasted images go to `imagens/` beside the file.
- **Find and replace**: `Ctrl+F` / `Ctrl+H`, F3 for the next; quotes and dashes match their
  typographic form.
- **Zoom**: `Ctrl` + mouse wheel enlarges or shrinks the page (50% to 200%); the number in the bar goes
  back to 100%.
- **Font of a passage**: the font list in the bar, as in a word processor — the ones that come with the
  extension (Literata, EB Garamond, handwriting, typewriter: embedded in the PDF) and those installed on
  Windows (except variable fonts, which print shops refuse). In the file:
  `[passage]{fonte="Gloria Hallelujah"}`; it comes out in the PDF and in Word.
- **Spelling**: the editor's own checker with LibreOffice's pt-BR dictionary (it doesn't depend on
  Windows having Portuguese) — also in the Claude Code box. Right-click brings suggestions, *Add to
  dictionary* (the folder's `dicionario.txt`, if it has one; else yours, beside the config) and
  *Ignore*; F7 goes to the next error.
- **Word**: clicking a `.docx` in the tree offers *Edit here* — the text becomes a `.md` beside it (with
  bold, italics, headings, lists, footnotes and images) and the `.docx` doesn't change — or *Open in
  Word*. The **Word** button in the header writes the document as a `.docx` beside it (it asks before
  replacing an existing one). Word's tables, colours and fonts don't come in.

## Reading (dyslexia)

A reading mode for people with dyslexia, as the **Leitura** extension (`plugins/leitura`). In any `.md`, the **Reading** button in the header opens a column beside the editor
with the text set for reading ease — edit on one side and read on the other, or hide the editor.

- **What research finds effective**, on by default: wider letter spacing (the best measured effect),
  a line height of 1.8, short lines (65 characters), left-aligned text, a cream glare-free background
  with dark but not black text, italics shown as bold, and a **reading ruler** that
  walks by the keyboard (↓ ↑ or Space step a line, a click puts it on the line) and dims the rest.
- **Settings** (the sliders in the bar): font — Atkinson Hyperlegible, Lexend, OpenDyslexic or the
  system's —, size, letter and word spacing, line height, line width, background (cream, yellow, blue,
  green, gray, dark, white), **syllables in alternating colours** (Portuguese syllable division by
  rules) and highlighted vowels. Everything is kept and applies to every document.
- **Read aloud** (▶): the system's voices (Windows' in the exe), with the word being said highlighted
  and the ruler following; the reading language (the editor's by default — a Portuguese book in an
  English editor picks Portuguese once), voice and speed in the settings, which warn when Windows has
  no voice for that language (*Settings → Time & language → Speech → Add voices*); double-click a
  paragraph to read from it; pause and stop.
- **Neural voices** (optional, on Windows): with the environment `vozes\instalar.ps1` (in the extension's
  folder: `%APPDATA%\FluxaCode\plugins\leitura`) makes in `%USERPROFILE%\fluxa-vozes` (Python 3.12 with Kokoro, Piper and the models, about 1 GB, all
  on the machine), the voice list gains **Kokoro · Alex**, **Kokoro · Dora** and **Piper · Faber**, in
  Portuguese. They read sentence by sentence — the next one is made while this one plays — with the
  word highlighted by the timing the voice itself gives. Their program (`vozes/vozes.py`) runs apart,
  in that environment's Python, and is not part of the editor: Piper and espeak-ng are GPL. Without
  the environment, the system's voices remain.

## Bible

The Bible inside the editor, to read and to study, as the **Bible** extension (`plugins/biblia`) —
with Claude Code reading the same sources.

- **Open texts**, every one public domain or Creative Commons: in English the Berean Standard
  Bible (the main one), World English Bible, King James, unfoldingWord Literal and Simplified Text;
  in Portuguese the Bíblia Literal Aberta (ULB) and the Bíblia Livre. No copyrighted translation is
  bundled; each source shows its license in the panel.
- **The Bible tab**: a box that takes a reference (`John 3:16`, `Psalm 23`, `Jo 3:16`) or words to
  search (accents ignored; `"a quoted phrase"`), the books and the chapters. The text opens in a
  column beside the editor, with adjustable type and a parallel translation.
- **Each verse opens** to the **original**: every Hebrew or Greek word with transliteration,
  parsing, Strong's number and its sense (the BSB tables); clicking a word brings **Strong's
  entry** with definition, derivation, occurrences and the most common senses. Plus the **cross
  references** (OpenBible.info), the **study notes** and the **questions** of unfoldingWord.
- **Copy** the verse as a Markdown quote, or **insert it into the open document**.
- **Studies**: *Bible: new study…* creates a `.md` in `studies/` from a six-step template
  (observation, context, the words in the original, parallels, interpretation, application), with
  the passage already quoted, opened in the visual editor — and readable in the reading mode.
- **Claude Code**: the tools `biblia_passagem`, `biblia_buscar`, `biblia_original`, `biblia_lexico`,
  `biblia_referencias`, `biblia_notas` and `biblia_termo` (all read-only) and the `estudo-biblico`
  skill, with the method and the rules: quote through the tool and never from memory, look at the
  original before saying what a word means, present the readings of the traditions without
  deciding, close with the sources. Commands `/biblia:study`, `/biblia:devotional`,
  `/biblia:questions`, `/biblia:outline` and `/biblia:word` (and the Portuguese `/biblia:estudo`,
  `devocional`, `perguntas`, `esboco`, `palavra`).
- **The data** (`plugins/biblia/data/biblia.sqlite`, 235 MB; 49 MB compressed) stays out of Git:
  `uv run python scripts/build_bible_data.py --src <folder with the sources> --download --pack`
  downloads the open sources it lacks (the URLs are in the script) and builds the database. The packages carry the
  `.xz`, which the editor unpacks on first use into the user's folder.

## Databases

- **Connections** (the *Databases* tab, the database icon): Oracle (*thin* mode, no Oracle Client to
  install; host/port/service or the TNS/EZConnect string), PostgreSQL, MySQL/MariaDB, SQL Server and
  SQLite — all with pure-Python drivers, inside the exe. Each one is **the project's**
  (`.fluxa-code/bancos.json`, without the password — safe to version) or **global** (valid in any
  folder). *Test* connects before saving.
- **Passwords**: never go to the browser nor sit in plain text. They are kept encrypted in the user's
  folder (`bancos-senhas.json`, beside `config.json`), with a key that is the user's alone (`bancos.key`;
  on Windows, also sealed with the Windows login). In an editor served over the web, the key can come
  from the `CE_BANCOS_KEY` variable. Or the connection asks for the password each time.
- **Structure**: schemas → tables/views → columns (the key marked), read on opening; a table's ▶ shows
  its data; double-click puts the name in the open `.sql`.
- **Queries**: every `.sql` gets the connection bar and the results underneath. `Ctrl+Enter` runs the
  statement at the cursor (or the selection); `Ctrl+Shift+Enter`, the whole file, statement by
  statement. In Oracle, PL/SQL blocks end on a line with only `/`, as in SQL Developer, and what they
  print (`DBMS_OUTPUT`) shows under the result. In SQL Server, a `GO` line separates batches, and a
  batch with variables or flow control (`DECLARE @x`, `IF`, `BEGIN … END`) goes whole, as in SSMS —
  each of its `SELECT`s in a tab, and the `PRINT` under the result. In MySQL, routines go between
  `DELIMITER $$` and `DELIMITER ;` lines, as in the `mysql` client. *New query* (on the connection, or
  *Open SQL* in the tree's right-click menu) opens `.fluxa-code/consultas/<connection>.sql`; on a
  table, *Open SQL with the SELECT* already writes its `SELECT * FROM`, ready for `Ctrl+Enter`.
- **Autocomplete**: after `FROM`/`JOIN` come the tables and views; after `alias.`, that table's columns
  (with the type); after `SCHEMA.`, its tables; elsewhere, the columns of the statement's tables — even
  those of a `FROM` after the cursor —, the dialect's functions and the SQL keywords. It opens as you
  type (or with `Ctrl+Space`); the connection opens by itself only when the password is stored.
- **Format** (`Shift+Alt+F`, the header button or the right-click menu): each statement by
  [sql-formatter](https://github.com/sql-formatter-org/sql-formatter), in the dialect of the file's
  connection; with a selection, only that. PL/SQL blocks go through an indenter of their own, which only
  redoes indentation and keyword case; SQLite triggers, MySQL routines, whole SQL Server batches,
  comments, `;` and the `/` and `GO` lines stay as they are. The options (standard, tabular or *river*
  style, indentation, upper case for keywords, functions, types and names, where AND/OR goes…) are in
  *Settings → SQL*, with an example that follows each change.
- **Load CSV** (right-click on a table in the tree): a `.csv` from the project or anywhere on the
  computer; separator and encoding detected (Excel's CSV in Portuguese: `;`, decimal comma,
  Windows-1252), the first rows with the table column for each file column — matched by name, which
  you can change — and the option to empty the table first. Numbers and dates (`22/10/2026`,
  `2026-10-22`) are converted by the column's type; an empty field becomes NULL. It is **all or
  nothing**: an error undoes the load and names the row (and the column, when the value doesn't fit).
  Without autocommit, the load waits for *Commit*. Tens of thousands of rows per second (SQL Server,
  about 12 thousand).
- **Right-click in the `.sql`**: *Run the selection* (or *the statement*) and *Run the file*, besides
  the editor's text actions.
- **Results**: a tab per statement; the grid loads more rows as you scroll and works like a
  spreadsheet — click, drag or `Shift`+click select a block; the column's name, the row's number or `#`
  select the column, the row or everything; arrows and `Shift`+arrows. `Ctrl+C` copies the block
  (pastes into Excel cells), `Ctrl+Shift+C` with the column names; double-click copies a cell; the
  right-click menu has all of it. *CSV* (in the footer or the right-click menu) runs the query again and
  writes **every** row to a `.csv` in the project folder — with `;` and decimal comma, as Excel in
  Portuguese opens it (changeable in *Settings → SQL*) — and offers to open it. An error shows the
  database's message and goes to the statement.
- **Transactions**: without *Auto commit* (the default), changes wait for **Commit** or **Rollback** in
  the bar; the yellow dot on the connection warns. With *Ask for confirmation* (the default), whatever
  changes data or structure asks first, listing the statements.
- **Claude Code**: uses the same connections, through the editor's tools (`bancos_conexoes`,
  `bancos_estrutura`, `bancos_consultar`, `bancos_plano`, `bancos_executar`). Querying runs without
  asking, in a read-only transaction; the execution plan comes out without running the statement;
  executing shows the SQL in the panel and waits for your *yes* (and commits if all goes well). It works
  on a connection of its own: your open transaction in the editor stays yours.
- **Skills for Claude Code** (`plugins/bancos/claude`): Oracle, PostgreSQL, MySQL/MariaDB, SQL Server
  and SQLite (dialect, data dictionary, plans), the safety rules (nothing that changes data unless you
  ask, count before an UPDATE/DELETE, Oracle DDL commits, no sqlplus/psql on the side, personal data
  only in aggregates) and recipes to analyse a table, investigate a slow query and document a schema.
  They go only to the conversations the editor opens (`--plugin-dir`): nothing is written to the
  project nor to your `~/.claude`. They can also be called directly: `/bancos:oracle`,
  `/bancos:analisar-tabela`…

## Claude Code

The assistant is **your** Claude Code: the editor has no API key and never sees your password. It is
an extension (`plugins/claude-code`); its settings are in its panel
(the gear), and *Settings → Claude Code* sends you there.

- **Where it runs**: in a Windows folder, Windows' `claude`; in a WSL folder (`\\wsl.localhost\...`),
  the `claude` **inside the distro** (through `wsl.exe`, like the terminal) — install it and sign in
  with your account there. Running the editor in WSL/Linux itself (`--server-only`), that one. When
  the machine's file names the company's server for the assistants (see Fluxa Code's README), it runs
  there: the panel's *Sign in* signs in to the server's Claude Code, and the login stays there.
- **Sign in**: with nobody signed in, the panel shows *Sign in with Claude* — Anthropic's page opens in
  a tab, you authorise and paste the code it shows. It is the same login as the terminal's and VS Code's.
- **Permissions**: reading inside the project runs on its own (including read-only commands: `ls`,
  `cat`, `grep`, `git status`…); editing and running commands ask, with the diff or the command in
  front of you, and warn when something leaves the project. *Always allow* remembers the program and
  the subcommand (`git status`) — never for `sed`, `rm`, `bash`, `python -c`…
- **Modes**: *ask first*, *edit on its own* (commands still ask) and *plan* (it only reads and plans;
  the plan shows with buttons to approve). `Shift+Tab` switches.
- **What it is doing**: the bottom line says whether it is thinking (and with how many tokens), which
  tool runs or which agent works, and for how long. An **agent** (subagent) shows as a single card, with
  its description, what it is doing now, the tokens and the time; opened, it shows its steps (the tools
  it used) and the summary it delivered — and a step that needs permission asks right there.
- **Previous conversations** (the clock in the panel): this folder's conversations — the ones Claude
  Code recorded, including the terminal's — reopen with the messages in view and continue where they
  stopped. The box at the top searches what you wrote in all of them (ignoring accents): a hit copies
  the prompt, or opens the conversation at it.
- **Search and copy**: the magnifier (or Ctrl+F in the panel) searches the conversation — Enter goes up
  to the older ones; the person button searches only your prompts (empty, it steps through them). Each
  message copies on hover (Claude's in Markdown); yours go back to the box with *Use again*. With the
  box empty, ↑ brings back what you already sent.
- **Prompts** are Claude Code commands: `.claude/commands/*.md` files of the project (and yours, in
  `~/.claude`), used as `/name` — here, in the terminal and in VS Code.
- **Skills** (`.skill`, the zip Claude generates): a click on the file in the tree — or *Install skill*
  in the panel, for one from the computer — installs it in the project's `.claude/skills/` (it goes with
  the repository) or in yours, for every project: the `~/.claude` of where Claude Code runs (in a WSL
  project, the distro's). It is valid in new conversations, as `/name`.
- **Settings** (the panel's gear): the account, the model, the effort, the starting mode, the send key,
  environment variables and the commands allowed for good.

Inside: the panel talks to a `claude -p` in stream-json; a `PreToolUse` hook asks the editor before
each tool through **files** in a temporary folder both sides can see (`/mnt/c/...` in WSL) — no port,
so it works from WSL without mirrored networking.

## Codex

The other assistant is **your** Codex (OpenAI), the same way: the editor has no API key and uses
your installation, your login (`~/.codex`) and your plan. It is an extension (`plugins/codex`), beside Claude Code at the top of the panel; its settings are in
*Settings → Codex*.

- **Where it runs**: the `codex` on the PATH — or, without one, the one VS Code's extension brings
  (`~/.vscode*/extensions/openai.chatgpt-*`), else, on Windows, the Codex app's
  (`%LOCALAPPDATA%\OpenAI\Codex\bin`). In a WSL folder, the one **inside the distro** (through
  `wsl.exe`, like the terminal).
- **Sign in**: with nobody signed in, *Sign in with ChatGPT* opens the page in the browser and comes
  back by itself. It is the same login as the terminal's and VS Code's.
- **Permissions** are Codex's own sandbox, set by the mode at every message: *ask first* — the
  sandbox only reads, so reading runs on its own and a change to files, or a command that writes or
  reaches the network, asks in the panel with the diff or the command; *edit on its own* — Codex's
  "Agent" mode: it writes inside the project, and only going beyond it asks; *plan* — Codex's own
  plan mode: it explores, may ask questions (answered in the panel) and writes a plan, which shows
  with the buttons to approve it. A command can be allowed for the rest of the conversation.
- **The editor's tools** (Bancos, Bible) reach it like Claude Code's: one that only reads runs on its
  own, any other asks.
- **Prompts and skills**, used as `/name`, listed in an empty conversation as in Claude Code's panel:
  the project's prompts (`.codex/prompts/*.md`, and Claude Code's commands in `.claude/commands/` —
  expanded by the editor, `$ARGUMENTS` is what you type after the name) and skills (`.agents/skills/`), yours (`~/.codex`), Codex's own, and the extensions'
  — the Bancos' skills, the Bible's skill and commands. *Install skill* puts a `.skill` in the project
  or in yours; *New prompt* writes one in `.codex/prompts/`.
- **Previous conversations** (the clock): Codex's threads of this folder — the terminal's and VS
  Code's too — reopen with the messages in view and go on. Search and copy are the panel's, as in
  Claude Code's (the prompt box, the search and the list of conversations are every assistant's).

Inside: the panel talks to a `codex app-server` (JSON-RPC over stdin/stdout, the channel VS Code's
extension uses); each conversation is one of its threads.

## LM Studio

A model running on your own computer, in [LM Studio](https://lmstudio.ai) (or any server that speaks
OpenAI's chat API), in the assistants' column. It is an extension (`plugins/lm-studio`); its settings
are in *Settings → LM Studio*.

- **Settings**: LM Studio's address (`http://localhost:1234/v1`, or the `LMSTUDIO_URL` variable), the
  model (*Detect models* lists what LM Studio has) and the context length, which reloads the model in
  LM Studio with that window.
- **With a folder open**, the model lists folders and reads files by itself. Writing a file and running
  a command come back as proposals, with the diff or the command, and happen only when you approve them
  (one by one, or all at once). A written file keeps its encoding (a Windows-1252 one stays so), and
  one that changed on disk after the proposal isn't written over.
- **Commands** run in the project's folder; one that runs out of time is ended with everything it
  started, and on Windows the output keeps its accents.
- The open file can go along with a message (the check box under the box).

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

## Publishing a version of an extension

1. The version in its `plugin.json` (and `fluxaCode`/`requires`, if it now needs newer ones), committed.
2. `git tag -a bancos-v1.0.1 -m "Bancos 1.0.1"` and `git push origin bancos-v1.0.1` — the tag must
   match that extension's version, or the run stops.
3. *Actions → Release* builds its `.zip` (the Bible's with its database, from the open sources),
   checks that Fluxa Code loads it, and leaves a **draft** release with it and its SHA-256, published
   by hand.

## License

Apache License 2.0 (`LICENSE`, `NOTICE`); the works of third parties they carry:
`THIRD_PARTY_NOTICES.md`.
