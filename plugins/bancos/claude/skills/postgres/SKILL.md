---
name: postgres
description: "SQL do PostgreSQL — dialeto (LIMIT, ILIKE, ::, jsonb, arrays, ON CONFLICT, RETURNING), datas e fusos, catálogo (information_schema e pg_catalog), estatísticas, DDL com pg_get_*def, EXPLAIN e armadilhas. Use ao escrever, revisar, explicar ou otimizar SQL numa conexão PostgreSQL do editor."
description-en: "PostgreSQL SQL — dialect (LIMIT, ILIKE, ::, jsonb, arrays, ON CONFLICT, RETURNING), dates and time zones, catalog (information_schema and pg_catalog), statistics, DDL with pg_get_*def, EXPLAIN and pitfalls. Use when writing, reviewing, explaining or optimizing SQL on one of the editor's PostgreSQL connections."
when_to_use: "A conexão é PostgreSQL, ou o usuário fala em Postgres, psql, jsonb, schema public, sequence/serial, plpgsql."
---

# PostgreSQL

Sempre pelas ferramentas do editor e com as regras de `bancos:usar-bancos`.

## Dialeto

- **Limitar e paginar**: `LIMIT 50`, `LIMIT 50 OFFSET 100` (com `ORDER BY`; em páginas profundas prefira `WHERE id > ultimo_id`).
- Identificadores sem aspas viram minúsculas; `"Nome"` diferencia caixa. Esquemas: `esquema.tabela`; sem esquema vale o `search_path` (em geral `public`).
- Conversão: `valor::integer`, `CAST(x AS date)`. Booleanos de verdade (`true/false`).
- Texto: `ILIKE` (sem diferenciar caixa), `~` / `~*` (regex), `concat_ws`, `split_part`, `string_agg(col, ', ' ORDER BY col)`.
- **Datas**: `timestamptz` guarda o instante (exibido no fuso da sessão), `timestamp` não tem fuso. `now()`, `current_date`, `date_trunc('month', d)`, `d + interval '7 days'`, `age(a, b)`, `extract(year from d)`. Para um dia: `d >= '2026-10-01' AND d < '2026-10-02'`.
- `NOT IN (subconsulta)` com NULL não devolve nada — prefira `NOT EXISTS`.
- **Upsert**: `INSERT ... ON CONFLICT (chave) DO UPDATE SET col = EXCLUDED.col` (ou `DO NOTHING`). `RETURNING` devolve as linhas alteradas.
- `DISTINCT ON (a) ... ORDER BY a, b` = a primeira linha de cada `a`.
- JSON: `doc->'campo'` (jsonb), `doc->>'campo'` (texto), `doc @> '{"k": 1}'`, `jsonb_array_elements`, `jsonb_build_object`.
- Arrays: `= ANY(arr)`, `array_agg`, `unnest`. Séries: `generate_series`.
- Analíticas: `row_number() over (partition by ... order by ...)`, `lag/lead`, `sum() over`.
- Chaves: `GENERATED ALWAYS AS IDENTITY` (ou `serial`); sequência: `nextval('seq')`.

## Catálogo (pela bancos_consultar)

```sql
-- tabelas e linhas estimadas (sem varrer)
SELECT n.nspname AS esquema, c.relname AS tabela, c.reltuples::bigint AS linhas_estimadas,
       pg_size_pretty(pg_total_relation_size(c.oid)) AS tamanho
  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE c.relkind IN ('r', 'p') AND n.nspname = 'public' ORDER BY c.reltuples DESC;
-- colunas
SELECT column_name, data_type, character_maximum_length, is_nullable, column_default
  FROM information_schema.columns WHERE table_schema = 'public' AND table_name = 't' ORDER BY ordinal_position;
-- estatísticas por coluna (do ANALYZE)
SELECT attname, null_frac, n_distinct, most_common_vals FROM pg_stats WHERE schemaname = 'public' AND tablename = 't';
-- restrições e índices, já como DDL
SELECT conname, contype, pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid = 'public.t'::regclass;
SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public' AND tablename = 't';
-- uso e manutenção
SELECT relname, seq_scan, idx_scan, n_live_tup, n_dead_tup, last_analyze, last_autoanalyze
  FROM pg_stat_user_tables WHERE relname = 't';
-- comentários, views e funções
SELECT obj_description('public.t'::regclass), col_description('public.t'::regclass, 1);
SELECT pg_get_viewdef('public.v'::regclass, true);
SELECT pg_get_functiondef('public.f'::regproc);
SELECT version();
```

Não há um "GET_DDL" de tabela: monte o `CREATE TABLE` a partir das colunas e das definições acima.

## Planos de execução

`bancos_plano` dá o `EXPLAIN` **sem executar**. `EXPLAIN (ANALYZE, BUFFERS)` pela `bancos_consultar` **executa** a consulta (a transação somente leitura impede alterações, mas uma consulta pesada pesa): só com licença do usuário.

Ao ler: `Seq Scan` numa tabela grande com filtro seletivo, estimativa de linhas muito longe do real (`ANALYZE` atrasado — veja `last_analyze`), `Nested Loop` sobre muitas linhas, `Sort` com `external merge` (memória), filtro com função na coluna ou `LIKE '%texto'` (não usa índice B-tree), conversões de tipo.

`ANALYZE`, `VACUUM`, `CREATE INDEX` (de preferência `CONCURRENTLY`) **alteram** o banco: proponha e só faça a pedido, por `bancos_executar`.

## Transações

No PostgreSQL o DDL é transacional (volta no rollback). Depois de um erro, a transação fica abortada até o rollback — a `bancos_executar` já desfaz tudo quando um comando falha.
