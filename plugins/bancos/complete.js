// Autocomplete in .sql files, through CodeMirror's show-hint (the code editor loads it).
// It reads the command around the cursor — the whole of it, so "SELECT a.| FROM t a" knows
// a — and offers, by where the cursor is:
//   after FROM, JOIN, UPDATE, INTO…  the tables and views (and the schemas)
//   after "alias." or "table."       that table's columns
//   after "SCHEMA."                  that schema's tables and views
//   elsewhere                        the columns of the command's tables, their aliases,
//                                    the functions and SQL's words
// The names come from the file's connection, through the same tree as the sidebar (and its
// cache): opened without asking when its password is stored, never asking for one.

import { connection, connectionOf, children, connectQuietly } from "./state.js";
import { options } from "./options.js";
import { keywordsFor, functionsFor, NOT_ALIAS } from "./sqlwords.js";

const IDENT = /[A-Za-z0-9_$#À-ɏ]/;
const TABLE_INTRO = new Set(["FROM", "JOIN", "UPDATE", "INTO", "USING", "TABLE"]);
const CLAUSES = new Set(["SELECT", "FROM", "WHERE", "ON", "SET", "GROUP", "ORDER", "HAVING", "VALUES", "INTO", "UPDATE", "USING", "BY", "JOIN"]);
const MAX_ITEMS = 150;
const ICON = {
  table: "table", view: "eye", column: "dot", key: "key-fill", schema: "diagram-3", alias: "link-45deg",
  function: "braces", keyword: "fonts", word: "text-left",
};

// --- reading the SQL --------------------------------------------------------------------

// The tokens of the text: words (with upper, and quoted for "names"), and single characters;
// strings, numbers and comments skipped. A ";" or a line with only "/" ends a command: those
// come as { type: "end" }.
function tokenize(text, dialect) {
  const out = [];
  let i = 0;
  const n = text.length;
  while (i < n) {
    const c = text[i];
    const next = text[i + 1];
    if (c === " " || c === "\t" || c === "\r" || c === "\n") { i++; continue; }
    if ((c === "-" && next === "-") || (c === "#" && dialect === "mysql")) { const j = text.indexOf("\n", i); i = j < 0 ? n : j + 1; continue; }
    if (c === "/" && next === "*") { const j = text.indexOf("*/", i + 2); i = j < 0 ? n : j + 2; continue; }
    if (c === "/" && /(^|\n)[ \t]*$/.test(text.slice(Math.max(0, i - 200), i)) && /^[ \t]*(\r?\n|$)/.test(text.slice(i + 1, i + 40))) {
      out.push({ type: "end", start: i, end: i + 1 });
      i++;
      continue;
    }
    // SQL Server's GO line ends a batch
    if (dialect === "mssql" && (c === "g" || c === "G") && /(^|\n)[ \t]*$/.test(text.slice(Math.max(0, i - 200), i))
        && /^GO[ \t]*(\d+[ \t]*)?(\r?\n|$)/i.test(text.slice(i, i + 40))) {
      out.push({ type: "end", start: i, end: i + 2 });
      i += 2;
      continue;
    }
    if (dialect === "oracle" && (c === "q" || c === "Q") && next === "'" && !IDENT.test(text[i - 1] ?? "")) {
      const close = { "[": "]", "(": ")", "{": "}", "<": ">" }[text[i + 2]] ?? text[i + 2];
      const j = text.indexOf(`${close}'`, i + 3);
      i = j < 0 ? n : j + 2;
      continue;
    }
    if (dialect === "postgres" && c === "$") {
      const tag = /^\$(?:[A-Za-z_][A-Za-z_0-9]*)?\$/.exec(text.slice(i, i + 64));
      if (tag) {
        const j = text.indexOf(tag[0], i + tag[0].length);
        i = j < 0 ? n : j + tag[0].length;
        continue;
      }
    }
    if (c === "'" || (c === '"' && dialect === "mysql")) { // MySQL: "…" is a string, with \ escapes
      let j = i + 1;
      while (j < n) {
        if (dialect === "mysql" && text[j] === "\\") { j += 2; continue; }
        if (text[j] === c) { if (text[j + 1] === c) { j += 2; continue; } break; }
        j++;
      }
      i = j + 1;
      continue;
    }
    if (c === '"' || (c === "`" && (dialect === "sqlite" || dialect === "mysql")) || (c === "[" && dialect === "mssql")) {
      const j = text.indexOf(c === "[" ? "]" : c, i + 1);
      const end = j < 0 ? n : j + 1;
      const name = text.slice(i + 1, j < 0 ? n : j);
      out.push({ type: "word", text: name, upper: name, quoted: true, start: i, end });
      i = end;
      continue;
    }
    if (IDENT.test(c)) {
      let j = i + 1;
      while (j < n && IDENT.test(text[j])) j++;
      const word = text.slice(i, j);
      if (!/^\d/.test(word)) out.push({ type: "word", text: word, upper: word.toUpperCase(), quoted: false, start: i, end: j });
      i = j;
      continue;
    }
    out.push({ type: c === ";" ? "end" : c, start: i, end: i + 1 });
    i++;
  }
  return out;
}

// The tokens of the command the offset is in.
function commandAt(tokens, offset) {
  let from = 0;
  let to = tokens.length;
  for (let k = 0; k < tokens.length; k++) {
    if (tokens[k].type !== "end") continue;
    if (tokens[k].end <= offset) from = k + 1;
    else { to = k; break; }
  }
  return tokens.slice(from, to);
}

const isWord = (t, upper) => t?.type === "word" && !t.quoted && (upper === undefined || t.upper === upper);
const nameOf = (t) => (t.quoted ? t.text : t.upper); // how the database reads a name: "Quoted" as is, else upper case

// schema.table (or just table) at k → { parts, next }
function nameAt(tokens, k) {
  const t = tokens[k];
  if (t?.type !== "word" || (!t.quoted && NOT_ALIAS.has(t.upper))) return null;
  const parts = [t];
  k++;
  while (tokens[k]?.type === "." && tokens[k + 1]?.type === "word") {
    parts.push(tokens[k + 1]);
    k += 2;
  }
  return { parts, next: k };
}

// [AS] alias at k → { name, next }
function aliasAt(tokens, k) {
  if (isWord(tokens[k], "AS")) k++;
  const t = tokens[k];
  if (t?.type === "word" && (t.quoted || !NOT_ALIAS.has(t.upper))) return { name: t, next: k + 1 };
  return null;
}

// The tables the command uses — { parts, alias } — and the names of its WITH queries.
function tablesOf(tokens) {
  const refs = [];
  const ctes = [];
  for (let k = 0; k < tokens.length; k++) {
    const t = tokens[k];
    if ((isWord(t, "WITH") || tokens[k]?.type === ",") && tokens[k + 1]?.type === "word" && isWord(tokens[k + 2], "AS")
        && tokens[k + 3]?.type === "(") {
      ctes.push(tokens[k + 1]);
      continue;
    }
    if (!isWord(t) || !TABLE_INTRO.has(t.upper)) continue;
    let j = k + 1;
    for (;;) {
      if (tokens[j]?.type === "(") { // a query in the FROM: (…) alias
        let depth = 0;
        do {
          if (tokens[j].type === "(") depth++;
          else if (tokens[j].type === ")") depth--;
          j++;
        } while (j < tokens.length && depth > 0);
        const alias = aliasAt(tokens, j);
        if (alias) { refs.push({ parts: null, alias: alias.name }); j = alias.next; }
      } else {
        const name = nameAt(tokens, j);
        if (!name) break;
        j = name.next;
        const alias = aliasAt(tokens, j);
        if (alias) j = alias.next;
        refs.push({ parts: name.parts, alias: alias?.name ?? null });
      }
      if (t.upper === "FROM" && tokens[j]?.type === ",") { j++; continue; }
      break;
    }
  }
  return { refs, ctes };
}

// The clause the token at k is in (the nearest clause word before it at the same depth).
function clauseBefore(tokens, k) {
  let depth = 0;
  for (let j = k; j >= 0; j--) {
    const t = tokens[j];
    if (t.type === ")") depth++;
    else if (t.type === "(") { if (depth === 0) return "("; depth--; }
    else if (depth === 0 && isWord(t) && CLAUSES.has(t.upper)) return t.upper;
  }
  return null;
}

// --- the database's names ---------------------------------------------------------------

const sameName = (token, label) => (token.quoted ? token.text === label : token.upper === label.toUpperCase());

async function schemasOf(ref) {
  return children(ref, "");
}

async function objectsOf(ref, schema) {
  const groups = await children(ref, schema.id);
  return (await Promise.all(groups.map((g) => children(ref, g.id)))).flat();
}

async function currentSchema(ref) {
  const list = await schemasOf(ref);
  return list.find((s) => s.current) ?? list[0] ?? null;
}

// The object a [schema.]table names, or null.
async function findObject(ref, parts) {
  const schemas = await schemasOf(ref);
  const schema = parts.length > 1 ? schemas.find((s) => sameName(parts[parts.length - 2], s.label)) : await currentSchema(ref);
  if (!schema) return null;
  const last = parts[parts.length - 1];
  return (await objectsOf(ref, schema)).find((o) => sameName(last, o.label)) ?? null;
}

async function columnsOf(ref, object) {
  return object ? children(ref, object.id) : [];
}

// --- the list ---------------------------------------------------------------------------

function needsQuotes(name, dialect) {
  if (dialect === "oracle") return !/^[A-Z][A-Z0-9_$#]*$/.test(name);
  if (dialect === "postgres") return !/^[a-z_][a-z0-9_$]*$/.test(name);
  return !/^[A-Za-z_][A-Za-z0-9_]*$/.test(name);
}

// A name in the database's own quotes: `x` in MySQL, [x] in SQL Server, "x" elsewhere.
function quoteName(name, dialect) {
  if (dialect === "mysql") return `\`${name.replace(/`/g, "``")}\``;
  if (dialect === "mssql") return `[${name.replace(/]/g, "]]")}]`;
  return `"${name.replace(/"/g, '""')}"`;
}

// How a name goes into the text: quoted when the database needs it; else in the case the
// user is typing (Oracle's names are upper case, and case doesn't matter to it).
function nameText(name, dialect, typed, isQuoted) {
  if (isQuoted || needsQuotes(name, dialect)) return quoteName(name, dialect);
  return dialect === "oracle" && typed.lower ? name.toLowerCase() : name;
}

function wordText(word, typed) {
  if (typed.lower) return word.toLowerCase();
  if (typed.text) return word.toUpperCase();
  return options().format.keywordCase === "lower" ? word.toLowerCase() : word.toUpperCase();
}

// 0: starts with what was typed; 1: a part after "_" or "." does; -1: no.
function matchRank(label, typed) {
  if (!typed.upper) return 0;
  const upper = label.toUpperCase();
  if (upper.startsWith(typed.upper)) return 0;
  return upper.includes(`_${typed.upper}`) || upper.includes(`.${typed.upper}`) ? 1 : -1;
}

function render(el, _data, item) {
  const icon = document.createElement("i");
  icon.className = `bd-ac-icon bi bi-${ICON[item.kind] ?? "dot"}`;
  const label = document.createElement("span");
  label.className = "bd-ac-label";
  label.textContent = item.displayText;
  el.append(icon, label);
  if (item.detail) {
    const detail = document.createElement("span");
    detail.className = "bd-ac-detail";
    detail.textContent = item.detail;
    el.append(detail);
  }
}

// A function goes in with its parentheses, the cursor between them.
function pickFunction(cm, data, item) {
  cm.replaceRange(`${item.text}()`, data.from, data.to, "complete");
  const at = cm.getCursor();
  cm.setCursor({ line: at.line, ch: at.ch - 1 });
}

// → show-hint's { list, from, to }, or null.
export async function complete(cm, path, hintOptions = {}) {
  const prefs = options().complete;
  if (!hintOptions.explicit && !prefs.whileTyping) return null;
  const cursor = cm.getCursor();
  const kindAtCursor = cm.getTokenAt(cursor).type ?? "";
  if (/string|comment/.test(kindAtCursor)) return null;

  const ref = connectionOf(path);
  const conn = ref ? connection(ref) : null;
  const dialect = conn?.kind ?? options().format.dialect;

  // what is being typed, and what comes right before it
  const line = cm.getLine(cursor.line);
  let start = cursor.ch;
  while (start > 0 && IDENT.test(line[start - 1])) start--;
  const typedText = line.slice(start, cursor.ch);
  if (/^\d/.test(typedText)) return null;
  const quoted = line[start - 1] === '"';
  const from = { line: cursor.line, ch: quoted ? start - 1 : start };
  const typed = { text: typedText, upper: typedText.toUpperCase(), lower: /[a-z]/.test(typedText) && typedText === typedText.toLowerCase() };

  const text = cm.getValue();
  const offset = cm.indexFromPos({ line: cursor.line, ch: quoted ? start - 1 : start });
  const command = commandAt(tokenize(text, dialect), offset);
  const before = command.filter((t) => t.end <= offset);
  const prev = before[before.length - 1];
  const qualified = prev?.type === ".";
  if (!typedText && !qualified && !hintOptions.explicit) return null;

  const items = [];
  const seen = new Set();
  const add = (label, kind, detail, insert, group, extra = {}) => {
    const rank = matchRank(label, typed);
    const key = `${kind}|${label}`;
    if (rank < 0 || seen.has(key) || (typedText && label.toUpperCase() === typed.upper)) return; // nothing left to type
    seen.add(key);
    items.push({ text: insert, displayText: label, className: `bd-ac is-${kind}`, kind, detail, render, order: [rank, group, label], ...extra });
  };
  const addColumns = (columns, table, group, many) => {
    for (const c of columns) {
      add(c.label, c.key ? "key" : "column", many ? `${c.dataType} · ${table}` : c.dataType,
        nameText(c.label, dialect, typed, quoted), group);
    }
  };

  const useDb = prefs.fromDatabase && ref && (await connectQuietly(ref));
  const { refs, ctes } = tablesOf(command);

  if (qualified) {
    // the names before the dot: alias, table, schema, schema.table
    const parts = [];
    let k = before.length - 2;
    while (before[k]?.type === "word") {
      parts.unshift(before[k]);
      if (before[k - 1]?.type !== ".") break;
      k -= 2;
    }
    if (!parts.length || !useDb) return null;
    if (parts.length === 1) {
      // (not the name being typed itself: "FROM loja." is a schema, not a table called LOJA)
      const used = refs.find((r) => r.alias && sameName(parts[0], nameOf(r.alias)))
        ?? refs.find((r) => r.parts && !r.parts.includes(parts[0]) && sameName(parts[0], nameOf(r.parts[r.parts.length - 1])));
      if (used?.parts) {
        const object = await findObject(ref, used.parts);
        addColumns(await columnsOf(ref, object), object?.label, 0, false);
      } else {
        const schema = (await schemasOf(ref)).find((s) => sameName(parts[0], s.label));
        if (schema) {
          for (const o of await objectsOf(ref, schema)) add(o.label, o.type, "", nameText(o.label, dialect, typed, quoted), 0);
        } else {
          const object = await findObject(ref, parts);
          addColumns(await columnsOf(ref, object), object?.label, 0, false);
        }
      }
    } else if (parts.length === 2) {
      const object = await findObject(ref, parts);
      addColumns(await columnsOf(ref, object), object?.label, 0, false);
    }
  } else {
    const tableSpot = isWord(prev) && TABLE_INTRO.has(prev.upper)
      || (isWord(prev) && (prev.upper === "DESC" || prev.upper === "DESCRIBE") && before.length === 1) // SQL*Plus's DESC table
      || (prev?.type === "," && clauseBefore(before, before.length - 2) === "FROM");
    if (tableSpot) {
      for (const c of ctes) add(c.text, "table", "WITH", nameText(c.text, dialect, typed, quoted || c.quoted), 0);
      if (useDb) {
        const schema = await currentSchema(ref);
        if (schema) for (const o of await objectsOf(ref, schema)) add(o.label, o.type, "", nameText(o.label, dialect, typed, quoted), 0);
        for (const s of await schemasOf(ref)) if (!s.current) add(s.label, "schema", "", nameText(s.label, dialect, typed, quoted), 1);
      }
    } else if (useDb) {
      const tables = [];
      for (const r of refs) {
        if (!r.parts) continue;
        const object = await findObject(ref, r.parts).catch(() => null);
        if (object && !tables.some((t) => t.object.id === object.id)) tables.push({ object, alias: r.alias });
      }
      for (const { object } of tables) addColumns(await columnsOf(ref, object), object.label, 0, tables.length > 1);
      for (const r of refs) {
        const name = r.alias ?? r.parts?.[r.parts.length - 1];
        if (name) add(name.text, "alias", r.alias && r.parts ? r.parts.map((p) => p.text).join(".") : "", name.quoted ? `"${name.text}"` : name.text, 1);
      }
    }
    if (!quoted) {
      for (const f of functionsFor(dialect)) add(f, "function", "", wordText(f, typed), 2, { hint: pickFunction });
      for (const w of keywordsFor(dialect)) add(w, "keyword", "", wordText(w, typed), 3);
      // the file's own words (variables, names from other commands) — the editor's old list
      if (typedText.length >= 2) {
        try {
          for (const w of window.CodeMirror?.hint?.anyword?.(cm, { word: /[\w$#]+/ })?.list ?? []) add(w, "word", "", w, 4);
        } catch { /* the anyword addon isn't loaded */ }
      }
    }
  }

  if (!items.length) return null;
  items.sort((a, b) => a.order[0] - b.order[0] || a.order[1] - b.order[1] || a.order[2].localeCompare(b.order[2]));
  return { list: items.slice(0, MAX_ITEMS), from, to: cursor };
}

// The code editor of a .sql file: this autocomplete in place of the generic one, Ctrl+Space
// asking for it (even with "while typing" off), and "." opening it. → what undoes it.
export function attachCompletion(cm, path) {
  const previous = cm.getOption("hintOptions");
  const hint = (editor, hintOptions) => complete(editor, path, hintOptions).catch((err) => {
    console.error("[bancos] autocomplete:", err);
    return null;
  });
  cm.setOption("hintOptions", { ...(previous ?? {}), hint, completeSingle: false, paddingForScrollbar: false });
  const keys = { "Ctrl-Space": (editor) => editor.showHint({ explicit: true, completeSingle: false }) };
  cm.addKeyMap(keys);
  const onInput = (editor, change) => {
    if (change.origin !== "+input" || change.text.join("") !== "." || editor.state.completionActive) return;
    if (options().complete.whileTyping) editor.showHint({ completeSingle: false });
  };
  cm.on("inputRead", onInput);
  return () => {
    cm.setOption("hintOptions", previous);
    cm.removeKeyMap(keys);
    cm.off("inputRead", onInput);
  };
}
