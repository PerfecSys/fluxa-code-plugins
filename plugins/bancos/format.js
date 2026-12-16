// "Format" for .sql files: each command through sql-formatter, in the dialect of the file's
// connection, with the options of Settings → SQL. The commands come from the
// same split that runs them (POST /split). Oracle's PL/SQL units — code sql-formatter
// breaks — go through our own indenter (plsql.js); SQLite triggers, MySQL routines and
// SQL Server's whole batches stay as written, and so do the comments between commands,
// the ";", the "/" and the GO lines.

import { api } from "./state.js";
import { formatPlsql } from "./plsql.js";

const LANGUAGE = { oracle: "plsql", postgres: "postgresql", mysql: "mysql", mssql: "transactsql", sqlite: "sqlite" };
let library = null; // sql-formatter, loaded the first time (280 KB)

// Only blanks and letter case may change: anything else (a word lost or added) means
// sql-formatter misread the command — it stays as it was.
const skeleton = (sql) => sql.replace(/\s+/g, "").toUpperCase();

// The blanks between two pieces: a space when they were on the same line, else one line
// break — or a blank line when there was one.
const glue = (blank) => {
  const breaks = (blank.match(/\n/g) ?? []).length;
  return breaks === 0 ? " " : breaks === 1 ? "\n" : "\n\n";
};

const COMMENT = /(\s*)(--[^\n]*|\/\*[\s\S]*?\*\/)/y;

// The comments in the blanks between two commands, as { space, text }, and the blanks
// after the last one.
function comments(gap) {
  const found = [];
  let at = 0;
  for (;;) {
    COMMENT.lastIndex = at;
    const m = COMMENT.exec(gap);
    if (!m) break;
    found.push({ space: m[1], text: m[2] });
    at = COMMENT.lastIndex;
  }
  return { found, rest: gap.slice(at) };
}

// → { text, kept } — the text formatted, and how many commands stayed as they were.
export async function formatSql(text, dialect, opts) {
  library ??= await import("./assets/sql-formatter/sql-formatter.js");
  const { statements } = await api("/split", { sql: text, dialect });
  const config = {
    language: LANGUAGE[dialect] ?? "sql",
    tabWidth: opts.tabWidth,
    useTabs: opts.useTabs,
    keywordCase: opts.keywordCase,
    functionCase: opts.functionCase,
    dataTypeCase: opts.dataTypeCase,
    identifierCase: opts.identifierCase,
    indentStyle: opts.indentStyle,
    logicalOperatorNewline: opts.logicalOperatorNewline,
    expressionWidth: opts.expressionWidth,
    denseOperators: opts.denseOperators,
    newlineBeforeSemicolon: opts.newlineBeforeSemicolon,
  };
  const between = "\n".repeat(Math.max(0, opts.linesBetweenQueries) + 1);
  let out = "";
  let kept = 0;
  let pos = 0;

  // The comments before a command (or at the end): one on the line where the previous
  // command ends stays there; the others go before the command, as they were spaced.
  const addGap = (gap) => {
    const { found, rest } = comments(gap);
    let first = true;
    for (const c of found) {
      if (first && out && !c.space.includes("\n")) out += ` ${c.text}`;
      else {
        out += out ? (first ? between : glue(c.space)) : "";
        out += c.text;
        first = false;
      }
    }
    return first ? null : rest; // null: no comment of its own line — the command keeps the usual spacing
  };

  for (const st of statements) {
    const after = addGap(text.slice(pos, st.start));
    let piece = text.slice(st.start, st.stop);
    if (st.block && dialect === "oracle") {
      // the unit re-indented; its "/" line (and whatever ends it) as it was
      const source = text.slice(st.start, st.end);
      try {
        const formatted = formatPlsql(source, opts).trimEnd();
        if (skeleton(formatted) === skeleton(source)) piece = formatted + text.slice(st.end, st.stop);
        else kept += 1;
      } catch {
        kept += 1;
      }
    } else if (!st.block) {
      // the ";" goes in (a comment before it needs the line break sql-formatter gives);
      // a "/" line stays a line of its own, after the command
      const slash = text.slice(st.end, st.stop).trim() === "/";
      const source = slash ? text.slice(st.start, st.end) : piece;
      try {
        // blank lines and the end trimmed, not the first line's spaces: in the tabular styles
        // they put SELECT in its column
        const formatted = library.format(source, config).replace(/^(?:[ \t]*\n)+/, "").trimEnd();
        if (skeleton(formatted) === skeleton(source)) piece = slash ? `${formatted}\n/` : formatted;
        else kept += 1;
      } catch {
        kept += 1;
      }
    }
    out += out ? (after === null ? between : glue(after)) : "";
    out += piece;
    pos = st.stop;
  }
  addGap(text.slice(pos));
  return { text: out ? `${out}\n` : text, kept };
}
