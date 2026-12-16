// "Format" for Oracle's PL/SQL units (a BEGIN/DECLARE block, CREATE PROCEDURE, FUNCTION,
// PACKAGE, TRIGGER, TYPE BODY), which sql-formatter breaks. On purpose a modest one: the
// lines stay the author's — only each line's indentation follows the blocks (DECLARE,
// BEGIN, EXCEPTION, IF, LOOP, CASE, END) and the words take the case of Settings → SQL.
// A line that continues a command (the FROM of a SELECT INTO, a parameter of a call)
// keeps its indentation relative to the command's first line. Strings, comments and
// "quoted names" are never touched.

import { functionsFor } from "./sqlwords.js";

const KEYWORDS = new Set(`
  ACCESSIBLE ADD AFTER AGGREGATE ALL ALTER AND ANY ARRAY AS ASC AT AUTHID AUTONOMOUS_TRANSACTION
  BEFORE BEGIN BETWEEN BODY BULK BY BYTE CALL CASCADE CASE CHAR_CS CHECK CLOSE COLLECT COLUMN
  COMMENT COMMIT COMPOUND CONNECT CONSTANT CONSTRAINT CONTINUE CREATE CROSS CURRENT CURRENT_USER
  CURSOR DECLARE DEFAULT DEFINER DELETE DESC DETERMINISTIC DISTINCT DROP EACH EDITIONABLE ELSE
  ELSIF END ERRORS EXCEPTION EXCEPTION_INIT EXCEPTIONS EXECUTE EXISTS EXIT EXTERNAL FALSE FETCH
  FIRST FOR FORALL FOREIGN FROM FULL FUNCTION GOTO GRANT GROUP HAVING IF IMMEDIATE IN INDEX
  INDICES INNER INSERT INSTEAD INTERSECT INTO IS JOIN KEY LANGUAGE LAST LEFT LEVEL LIKE LIMIT LOCK
  LOOP MATCHED MEMBER MERGE MINUS MODE NATURAL NEW NEXT NO NOCOPY NOT NOWAIT NULL NULLS OBJECT OF
  OFFSET OLD ON ONLY OPEN OR ORDER OTHERS OUT OUTER OVER OVERRIDING PACKAGE PARALLEL_ENABLE
  PARTITION PIPE PIPELINED PRAGMA PRIMARY PRIOR PROCEDURE RAISE RANGE RECORD REF REFERENCES
  REFERENCING REPLACE RESULT_CACHE RETURN RETURNING REVERSE RIGHT ROLLBACK ROW ROWS ROWTYPE
  SAVEPOINT SELECT SERIALLY_REUSABLE SET SOME START STATEMENT SUBTYPE TABLE THEN TO TRIGGER TRUE
  TYPE UNDER UNION UNIQUE UPDATE USING VALUES VARRAY VARYING VIEW WHEN WHERE WHILE WITH WORK
  SYSDATE SYSTIMESTAMP ROWNUM SQLCODE SQLERRM NO_DATA_FOUND TOO_MANY_ROWS DUP_VAL_ON_INDEX
  ZERO_DIVIDE INVALID_NUMBER VALUE_ERROR INVALID_CURSOR CURSOR_ALREADY_OPEN PROGRAM_ERROR
  STORAGE_ERROR TIMEOUT_ON_RESOURCE LOGIN_DENIED ROWTYPE_MISMATCH COLLECTION_IS_NULL
  SUBSCRIPT_BEYOND_COUNT SUBSCRIPT_OUTSIDE_LIMIT CASE_NOT_FOUND
`.trim().split(/\s+/));

const DATA_TYPES = new Set(`
  BFILE BINARY_DOUBLE BINARY_FLOAT BINARY_INTEGER BLOB BOOLEAN CHAR CHARACTER CLOB DATE DEC
  DECIMAL DOUBLE FLOAT INT INTEGER INTERVAL LONG NATURALN NCHAR NCLOB NUMBER NUMERIC NVARCHAR2
  PLS_INTEGER POSITIVE POSITIVEN RAW REAL ROWID SIGNTYPE SIMPLE_INTEGER SMALLINT STRING TIMESTAMP
  UROWID VARCHAR VARCHAR2 XMLTYPE
`.trim().split(/\s+/));

// q'[…]' and its other delimiters
const Q_CLOSE = { "[": "]", "{": "}", "(": ")", "<": ">" };

function tokenize(text) {
  const out = [];
  let i = 0;
  const push = (type, end) => { out.push({ type, text: text.slice(i, end) }); i = end; };
  while (i < text.length) {
    const c = text[i];
    const rest = text.slice(i, i + 3);
    if (c === "\n") push("nl", i + 1);
    else if (c === " " || c === "\t" || c === "\r") push("ws", i + text.slice(i).match(/^[ \t\r]+/)[0].length);
    else if (rest.startsWith("--")) {
      const end = text.indexOf("\n", i);
      push("comment", end < 0 ? text.length : end);
    } else if (rest.startsWith("/*")) {
      const end = text.indexOf("*/", i + 2);
      push("comment", end < 0 ? text.length : end + 2);
    } else if (/^[nN]?[qQ]'/.test(rest)) {
      const open = text.indexOf("'", i) + 1;
      const delim = text[open];
      const close = `${Q_CLOSE[delim] ?? delim}'`;
      const end = text.indexOf(close, open + 1);
      push("string", end < 0 ? text.length : end + 2);
    } else if (c === "'") {
      let j = i + 1;
      for (;;) {
        const k = text.indexOf("'", j);
        if (k < 0) { j = text.length; break; }
        if (text[k + 1] === "'") { j = k + 2; continue; }
        j = k + 1;
        break;
      }
      push("string", j);
    } else if (c === '"') {
      const end = text.indexOf('"', i + 1);
      push("name", end < 0 ? text.length : end + 1);
    } else if (/[\p{L}_$#]/u.test(c)) push("word", i + text.slice(i).match(/^[\p{L}\p{N}_$#]+/u)[0].length);
    else if (/\d/.test(c)) push("num", i + text.slice(i).match(/^\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/)[0].length);
    else push("punct", i + 1);
  }
  return out;
}

function caseOf(word, mode) {
  if (mode === "upper") return word.toUpperCase();
  if (mode === "lower") return word.toLowerCase();
  return word;
}

const columns = (indent, tabWidth) => [...indent].reduce((n, ch) => (ch === "\t" ? n + tabWidth - (n % tabWidth) : n + 1), 0);

// → the unit formatted. text: one unit, without its "/" line.
export function formatPlsql(text, opts = {}) {
  const tabWidth = opts.tabWidth || 4;
  const pad = (cols) => (opts.useTabs
    ? "\t".repeat(Math.floor(cols / tabWidth)) + " ".repeat(cols % tabWidth)
    : " ".repeat(cols));
  const functions = new Set(functionsFor("oracle").map((f) => f.toUpperCase()));
  const tokens = tokenize(text);

  const stack = []; // { type: decl | body | if | loop | case | xcase, base, inner, ... }
  const depth = () => (stack.length ? stack[stack.length - 1].inner : 0);
  const top = () => stack[stack.length - 1];
  let stmtStart = true;  // the next token starts a command
  let stmtDepth = 0;     // the depth where the current command started
  let header = false;    // inside "PROCEDURE x (…) RETURN …" before its IS/AS
  let headerBase = 0;
  let parens = 0;
  const consumed = new Set(); // the IF of "END IF", the LOOP of "END LOOP"… (END takes them)

  const nextWord = (from) => {
    for (let j = from + 1; j < tokens.length; j++) {
      const tk = tokens[j];
      if (tk.type === "word") return { word: tk.text.toUpperCase(), index: j };
      if (tk.type !== "ws" && tk.type !== "nl" && tk.type !== "comment") return null;
    }
    return null;
  };

  // One significant token. Returns the depth for its line when it starts one and moves it
  // (END, BEGIN after a declaration section, ELSE…), else undefined.
  function step(tk, index) {
    const starting = stmtStart;
    if (starting) stmtDepth = depth();
    stmtStart = false;
    if (tk.type === "punct") {
      if (tk.text === "(") parens += 1;
      else if (tk.text === ")") parens = Math.max(0, parens - 1);
      else if (tk.text === ";") { stmtStart = true; header = false; }
      return undefined;
    }
    if (tk.type !== "word") return undefined;
    const w = tk.text.toUpperCase();
    if (consumed.has(index)) return undefined;
    const t = top();
    switch (w) {
      case "DECLARE": {
        const at = depth();
        stack.push({ type: "decl", base: at, inner: at + 1 });
        stmtStart = true;
        header = false;
        return at;
      }
      case "PROCEDURE": case "FUNCTION": case "PACKAGE": case "TRIGGER":
        header = true;
        headerBase = stmtDepth;
        return undefined;
      case "TYPE":
        if (nextWord(index)?.word === "BODY") { header = true; headerBase = stmtDepth; }
        return undefined;
      case "IS": case "AS":
        if (header && parens === 0) {
          stack.push({ type: "decl", base: headerBase, inner: headerBase + 1 });
          header = false;
          stmtStart = true;
        }
        return undefined;
      case "BEGIN": {
        header = false;
        stmtStart = true;
        if (t?.type === "decl") { t.type = "body"; return t.base; }
        const at = depth();
        stack.push({ type: "body", base: at, inner: at + 1 });
        return at;
      }
      case "EXCEPTION":
        if (t?.type === "body" && starting && nextWord(index)?.word === "WHEN") {
          t.handlers = true;
          t.inner = t.base + 1;
          stmtStart = true;
          return t.base;
        }
        return undefined;
      case "WHEN": // an arm of a CASE statement or an exception handler (not EXIT WHEN)
        if ((t?.type === "case" && (starting || t.awaitWhen)) || (starting && t?.type === "body" && t.handlers)) {
          t.awaitWhen = false;
          t.inner = t.base + 1;
          t.awaitThen = true;
          return t.base + 1;
        }
        return undefined;
      case "THEN":
        if (t?.awaitThen) {
          t.awaitThen = false;
          if (t.type !== "if") t.inner = t.base + 2;
          stmtStart = true;
        }
        return undefined;
      case "IF":
        if (starting) {
          const at = depth();
          stack.push({ type: "if", base: at, inner: at + 1, awaitThen: true });
          return at;
        }
        return undefined;
      case "ELSIF":
        if (t?.type === "if") { t.awaitThen = true; return t.base; }
        return undefined;
      case "ELSE":
        if (t?.type === "if") { stmtStart = true; return t.base; }
        if (t?.type === "case") { t.inner = t.base + 2; stmtStart = true; return t.base + 1; }
        return undefined;
      case "LOOP":
        stack.push({ type: "loop", base: stmtDepth, inner: stmtDepth + 1 });
        stmtStart = true;
        return undefined;
      case "CASE":
        if (starting && parens === 0) {
          const at = depth();
          stack.push({ type: "case", base: at, inner: at + 1, awaitWhen: true });
          return at;
        }
        stack.push({ type: "xcase" });
        return undefined;
      case "END": {
        const next = nextWord(index);
        if (next && ["IF", "LOOP", "CASE"].includes(next.word)) consumed.add(next.index);
        if (t?.type === "xcase" && next?.word !== "CASE") { stack.pop(); return undefined; }
        const closed = stack.pop();
        return closed ? closed.base : undefined;
      }
      default:
        return undefined;
    }
  }

  function wordCase(tk, index) {
    if (opts.keywordCase === undefined) return tk.text;
    const w = tk.text.toUpperCase();
    const next = tokens.slice(index + 1).find((x) => x.type !== "ws");
    const previous = tokens.slice(0, index).reverse().find((x) => x.type !== "ws");
    if (previous?.type === "punct" && previous.text === ":") return tk.text; // a bind variable, :new, :old
    if (previous?.type === "punct" && previous.text === ".") return caseOf(tk.text, opts.identifierCase);
    if (DATA_TYPES.has(w)) return caseOf(tk.text, opts.dataTypeCase);
    if (next?.type === "punct" && next.text === "(" && functions.has(w)) return caseOf(tk.text, opts.functionCase);
    if (KEYWORDS.has(w)) return caseOf(tk.text, opts.keywordCase);
    return caseOf(tk.text, opts.identifierCase);
  }

  let out = "";
  let head = { orig: 0, cols: 0 }; // the current command's first line: its indent before and after
  let i = 0;
  while (i < tokens.length) {
    // one line: its indentation, then its tokens up to the line break
    let orig = "";
    if (tokens[i].type === "ws") orig = tokens[i++].text;
    if (i >= tokens.length || tokens[i].type === "nl") { // an empty line
      if (i < tokens.length) { out += "\n"; i += 1; }
      continue;
    }
    const origCols = columns(orig, tabWidth);
    const isComment = tokens[i].type === "comment";
    const wasStart = stmtStart;
    let lineDepth;
    if (!isComment) lineDepth = step(tokens[i], i);
    let cols;
    if (lineDepth !== undefined) cols = lineDepth * tabWidth;
    else if (wasStart) cols = (isComment ? depth() : stmtDepth) * tabWidth;
    else cols = head.cols + (origCols > head.orig ? origCols - head.orig : tabWidth);
    if (!isComment && (wasStart || lineDepth !== undefined)) head = { orig: origCols, cols };
    let line = pad(cols);
    let k = i;
    for (; k < tokens.length && tokens[k].type !== "nl"; k++) {
      const tk = tokens[k];
      if (k > i && tk.type !== "ws" && tk.type !== "comment") step(tk, k);
      line += tk.type === "word" ? wordCase(tk, k) : tk.text;
    }
    out += line.replace(/[ \t\r]+$/, "");
    if (k < tokens.length) out += "\n";
    i = k + 1;
  }
  return out;
}
