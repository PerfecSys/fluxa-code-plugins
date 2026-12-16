---
name: sqlite
description: "SQL do SQLite — tipagem por afinidade, datas em texto, PRAGMAs de estrutura (table_info, index_list, foreign_key_list), sqlite_schema, EXPLAIN QUERY PLAN, limites do ALTER TABLE e armadilhas. Use ao escrever, revisar ou otimizar SQL numa conexão SQLite do editor."
description-en: "SQLite SQL — type affinity, dates as text, structure PRAGMAs (table_info, index_list, foreign_key_list), sqlite_schema, EXPLAIN QUERY PLAN, ALTER TABLE limits and pitfalls. Use when writing, reviewing or optimizing SQL on one of the editor's SQLite connections."
when_to_use: "A conexão é SQLite, ou o usuário fala em SQLite, arquivo .db/.sqlite, PRAGMA."
---

# SQLite

Sempre pelas ferramentas do editor e com as regras de `bancos:usar-bancos`. O banco é um arquivo: não o altere nem o copie por outras ferramentas enquanto o editor o usa.

## Dialeto

- `LIMIT n OFFSET m`; concatenação `||`; `group_concat(col, ', ')`; `IFNULL`/`COALESCE`; `IIF(cond, a, b)`.
- **Tipagem por afinidade**: a coluna declara um tipo, mas aceita qualquer valor (exceto em tabelas `STRICT`). Compare com o tipo certo — `'10'` (texto) ≠ `10` (número). Veja o que há com `typeof(col)`.
- **Booleanos** são 0/1. **Datas** não têm tipo: em geral texto ISO (`'2026-10-20 15:30:00'`), que ordena e compara bem. Funções: `date('now')`, `datetime(col, '+7 days')`, `strftime('%Y-%m', col)`, `julianday(a) - julianday(b)` (dias).
- `NOT IN (subconsulta)` com NULL não devolve nada — prefira `NOT EXISTS`.
- Upsert: `INSERT ... ON CONFLICT(chave) DO UPDATE SET col = excluded.col`; `INSERT OR IGNORE` / `OR REPLACE` (o REPLACE apaga e reinsere a linha). `RETURNING` (3.35+).
- JSON: `json_extract(doc, '$.campo')`, `doc ->> '$.campo'` (3.38+), `json_each`.
- Janelas (3.25+): `row_number() over (...)`. `RIGHT`/`FULL JOIN` só a partir da 3.39.
- Chaves estrangeiras só valem com `PRAGMA foreign_keys = ON` (por conexão).
- `ALTER TABLE` só renomeia, acrescenta coluna e (3.35+) remove coluna; o resto exige recriar a tabela — proponha o roteiro e peça licença.
- Versão: `SELECT sqlite_version();`.

## Estrutura (pela bancos_consultar)

```sql
SELECT type, name, tbl_name, sql FROM sqlite_schema ORDER BY type, name;   -- sqlite_master em versões antigas
PRAGMA table_info('t');            -- cid, name, type, notnull, dflt_value, pk
PRAGMA index_list('t');            -- índices da tabela
PRAGMA index_info('idx');          -- colunas de um índice
PRAGMA foreign_key_list('t');      -- chaves estrangeiras
SELECT * FROM sqlite_stat1;        -- estatísticas (só depois de um ANALYZE)
```

O DDL de cada objeto está na coluna `sql` de `sqlite_schema`.

## Planos de execução

`bancos_plano` dá o `EXPLAIN QUERY PLAN` sem executar. Ao ler: `SCAN t` = varre a tabela; `SEARCH t USING INDEX ...` = usa índice; `USE TEMP B-TREE FOR ORDER BY` = ordena sem índice. Funções sobre a coluna no `WHERE` e `LIKE '%texto'` impedem o índice.

`ANALYZE`, `VACUUM`, `CREATE INDEX` **alteram** o banco: proponha e só faça a pedido, por `bancos_executar`.
