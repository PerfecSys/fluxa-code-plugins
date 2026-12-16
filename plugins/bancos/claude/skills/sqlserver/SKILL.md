---
name: sqlserver
description: "T-SQL do SQL Server e do Azure SQL — dialeto (TOP, OFFSET/FETCH, colchetes, N'', variáveis, lotes e GO, MERGE, OUTPUT), datas, catálogo (sys.* e information_schema), estatísticas, DDL, SHOWPLAN, PRINT e armadilhas. Use ao escrever, revisar, explicar ou otimizar SQL numa conexão SQL Server do editor."
description-en: "SQL Server and Azure SQL T-SQL — dialect (TOP, OFFSET/FETCH, brackets, N'', variables, batches and GO, MERGE, OUTPUT), dates, catalog (sys.* and information_schema), statistics, DDL, SHOWPLAN, PRINT and pitfalls. Use when writing, reviewing, explaining or optimizing SQL on one of the editor's SQL Server connections."
when_to_use: "A conexão é SQL Server ou Azure SQL, ou o usuário fala em T-SQL, SSMS, dbo, NOLOCK, stored procedure do SQL Server, GO."
---

# SQL Server (T-SQL)

Sempre pelas ferramentas do editor e com as regras de `bancos:usar-bancos`.

## Dialeto

- **Limitar e paginar**: `SELECT TOP (50) ...`, ou `ORDER BY ... OFFSET 100 ROWS FETCH NEXT 50 ROWS ONLY`.
- Nomes: `[nome com espaço]` (ou `"nome"`). Esquemas: `esquema.tabela`, em geral `dbo`. Outro banco do mesmo servidor: `banco.esquema.tabela`.
- Texto Unicode: `N'São Paulo'` (sem o `N`, acentos fora da página de código se perdem). `+` concatena; `CONCAT` trata NULL como vazio. `STRING_AGG(col, ', ') WITHIN GROUP (ORDER BY col)`.
- Comparação de texto segue a collation (em geral sem diferenciar caixa, com acento: `..._CI_AS`).
- `ISNULL(a, b)`, `COALESCE`, `IIF(cond, a, b)`, `CASE`. `TRY_CAST`/`TRY_CONVERT` devolvem NULL em vez de erro. `BIT` é o booleano (1/0).
- **Datas**: `GETDATE()`, `SYSDATETIME()`, `DATEADD(day, 7, d)`, `DATEDIFF(day, a, b)`, `EOMONTH(d)`, `FORMAT(d, 'dd/MM/yyyy')` (lento em volume), `CONVERT(varchar(10), d, 103)`. `datetime2` e `datetimeoffset` preferíveis a `datetime`. Para um dia: `d >= '20261001' AND d < '20261002'`.
- **Variáveis vivem no lote**: `DECLARE @n int = 5;` só vale até o próximo `GO`. O editor manda inteiro um lote com `DECLARE @`, `BEGIN ... END`, `IF` ou `WHILE`; separe lotes com uma linha só com `GO`.
- `MERGE` (cuidado com condições de corrida; muitos preferem `UPDATE` + `INSERT`), `OUTPUT inserted.*, deleted.*` devolve as linhas alteradas.
- `CROSS APPLY` / `OUTER APPLY` para funções de tabela e "top N por grupo".
- `WITH (NOLOCK)` lê dados não confirmados e pode pular ou repetir linhas: não use para números que importam.
- `PRINT` aparece no resultado da ferramenta como as mensagens do lote.

## Catálogo (pela bancos_consultar)

```sql
-- tabelas, linhas e tamanho (sem varrer)
SELECT s.name AS esquema, t.name AS tabela, SUM(p.rows) AS linhas,
       CAST(SUM(a.total_pages) * 8 / 1024.0 AS decimal(12, 1)) AS mb
  FROM sys.tables t JOIN sys.schemas s ON s.schema_id = t.schema_id
  JOIN sys.partitions p ON p.object_id = t.object_id AND p.index_id IN (0, 1)
  JOIN sys.allocation_units a ON a.container_id = p.partition_id
 GROUP BY s.name, t.name ORDER BY mb DESC;
-- colunas
SELECT column_name, data_type, character_maximum_length, numeric_precision, numeric_scale, is_nullable, column_default
  FROM information_schema.columns WHERE table_schema = 'dbo' AND table_name = 't' ORDER BY ordinal_position;
-- índices e suas colunas
SELECT i.name AS indice, i.type_desc, i.is_unique, i.is_primary_key, c.name AS coluna, ic.key_ordinal, ic.is_included_column
  FROM sys.indexes i JOIN sys.index_columns ic ON ic.object_id = i.object_id AND ic.index_id = i.index_id
  JOIN sys.columns c ON c.object_id = ic.object_id AND c.column_id = ic.column_id
 WHERE i.object_id = OBJECT_ID('dbo.t') ORDER BY i.name, ic.key_ordinal;
-- chaves estrangeiras
SELECT f.name AS fk, OBJECT_NAME(f.referenced_object_id) AS referencia, COL_NAME(fc.parent_object_id, fc.parent_column_id) AS coluna
  FROM sys.foreign_keys f JOIN sys.foreign_key_columns fc ON fc.constraint_object_id = f.object_id
 WHERE f.parent_object_id = OBJECT_ID('dbo.t');
-- estatísticas: quando foram atualizadas
SELECT s.name, STATS_DATE(s.object_id, s.stats_id) AS atualizada FROM sys.stats s WHERE s.object_id = OBJECT_ID('dbo.t');
-- código de views, procedures, funções e gatilhos
SELECT o.name, o.type_desc, m.definition FROM sys.sql_modules m JOIN sys.objects o ON o.object_id = m.object_id;
SELECT @@VERSION, DB_NAME(), SUSER_SNAME(), SCHEMA_NAME();
```

Não há um "SHOW CREATE TABLE": monte o `CREATE TABLE` a partir das colunas, índices e chaves acima. O código de views e rotinas está em `sys.sql_modules.definition` (ou `OBJECT_DEFINITION(OBJECT_ID('dbo.v'))`).

## Planos de execução

`bancos_plano` liga o `SHOWPLAN_TEXT`: o comando **compila e não roda**, e o plano volta como texto. `SET STATISTICS IO, TIME ON` com a consulta de verdade a **executa**: só com licença.

Ao ler: `Table Scan` / `Clustered Index Scan` numa tabela grande com filtro seletivo, `Key Lookup` repetido milhares de vezes (índice sem as colunas do `SELECT` — sugira `INCLUDE`), `Sort` e `Hash Match` sobre muitas linhas, conversão implícita (`CONVERT_IMPLICIT`: `varchar` comparado com `N'...'`), função na coluna do filtro, `LIKE '%texto'`.

`UPDATE STATISTICS`, `CREATE INDEX` (de preferência `WITH (ONLINE = ON)` nas edições que têm) e `ALTER INDEX ... REBUILD` **alteram** o banco: proponha e só faça a pedido, por `bancos_executar`.

## Segurança e transações

O SQL Server **não tem transação somente leitura**: na `bancos_consultar`, o que garante a leitura é a ferramenta recusar o que não lê (INSERT, UPDATE, DELETE, MERGE, EXEC, SELECT INTO…) e desfazer tudo no fim. Por isso não chame procedures (`EXEC`) para "consultar": elas só vão pela `bancos_executar`, a pedido.

O DDL é transacional (volta no rollback). `SET XACT_ABORT ON` faz um erro desfazer a transação inteira.
