// The plugin's preferences — how the SQL formatter writes and how the autocomplete
// behaves — the same in every folder. Kept in the browser's storage, which the exe keeps
// too (frontend/storage.js).

const KEY = "ce-bancos-opcoes";

// sql-formatter's options (https://github.com/sql-formatter-org/sql-formatter), plus the
// dialect for a file that has no connection.
export const FORMAT_DEFAULTS = {
  dialect: "oracle",               // oracle | postgres | mysql | mssql | sqlite
  indentStyle: "standard",         // standard | tabularLeft | tabularRight
  tabWidth: 4,
  useTabs: false,
  keywordCase: "upper",            // upper | lower | preserve
  functionCase: "preserve",
  dataTypeCase: "upper",
  identifierCase: "preserve",
  logicalOperatorNewline: "before", // AND/OR at the start of the line, or at the end
  expressionWidth: 50,             // a parenthesis this long or shorter stays on one line
  linesBetweenQueries: 1,          // blank lines between commands
  denseOperators: false,           // a=b instead of a = b
  newlineBeforeSemicolon: false,   // the ";" on a line of its own
};

// "CSV" of a result: Excel in Portuguese opens ";" with 12,5 as numbers.
export const EXPORT_DEFAULTS = {
  separator: ";",      // ; | , | \t
  decimalComma: true,  // 12,5 instead of 12.5
};

export const COMPLETE_DEFAULTS = {
  whileTyping: true,   // the list opens by itself (otherwise only Ctrl+Space)
  fromDatabase: true,  // schemas, tables and columns of the file's connection
};

let current = null;

function read() {
  let stored = {};
  try { stored = JSON.parse(localStorage.getItem(KEY)) ?? {}; } catch { /* private mode, bad JSON */ }
  return {
    format: { ...FORMAT_DEFAULTS, ...(stored.format ?? {}) },
    complete: { ...COMPLETE_DEFAULTS, ...(stored.complete ?? {}) },
    export: { ...EXPORT_DEFAULTS, ...(stored.export ?? {}) },
  };
}

export function options() {
  current ??= read();
  return current;
}

// patch: { format: {…} }, { complete: {…} } and/or { export: {…} }, merged into what's there.
export function setOptions(patch) {
  const now = options();
  current = {
    format: { ...now.format, ...(patch.format ?? {}) },
    complete: { ...now.complete, ...(patch.complete ?? {}) },
    export: { ...now.export, ...(patch.export ?? {}) },
  };
  try { localStorage.setItem(KEY, JSON.stringify(current)); } catch { /* private mode */ }
  return current;
}

export function resetFormat() {
  return setOptions({ format: FORMAT_DEFAULTS });
}
