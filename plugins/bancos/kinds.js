// The databases the plugin talks to, in the order the connection dialog offers them, with
// their names and default ports (the backend's store.py keeps the same list).

export const KINDS = [
  { kind: "oracle", label: "Oracle", port: 1521 },
  { kind: "postgres", label: "PostgreSQL", port: 5432 },
  { kind: "mysql", label: "MySQL / MariaDB", port: 3306 },
  { kind: "mssql", label: "SQL Server", port: 1433 },
  { kind: "sqlite", label: "SQLite" },
];

const BY_KIND = Object.fromEntries(KINDS.map((k) => [k.kind, k]));

export const kindLabel = (kind) => BY_KIND[kind]?.label ?? kind;
export const defaultPort = (kind) => BY_KIND[kind]?.port ?? "";
