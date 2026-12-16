---
name: consulta-lenta
description: "Roteiro para investigar e melhorar uma consulta SQL lenta pelo editor — plano de execução sem executar (bancos_plano), estatísticas, índices, predicados que impedem índice, reescritas e comparação de planos — propondo índices e mudanças sem aplicá-los sozinho. Use quando uma consulta ou relatório estiver lento ou o usuário pedir para otimizar SQL."
description-en: "A script to investigate and improve a slow SQL query through the editor — execution plan without running it (bancos_plano), statistics, indexes, predicates that defeat indexes, rewrites and plan comparison — proposing indexes and changes without applying them alone. Use when a query or report is slow or the user asks to optimize SQL."
when_to_use: "'essa consulta está lenta', 'otimize esse SQL', 'por que demora', 'precisa de índice?', 'plano de execução', 'full table scan'."
---

# Consulta lenta

Leia `bancos:usar-bancos` (segurança) e a skill do banco (`bancos:oracle`, `bancos:postgres`, `bancos:mysql`, `bancos:sqlserver`, `bancos:sqlite`).

## 1. Entender sem executar

1. Pegue o SQL exato (do arquivo aberto ou do usuário) e as tabelas envolvidas (`bancos_estrutura`).
2. `bancos_plano` com o SQL — **ele não executa**. Não rode a consulta pesada para medir tempo; se o tempo real for indispensável, peça licença (PostgreSQL: `EXPLAIN (ANALYZE, BUFFERS)` e MySQL: `EXPLAIN ANALYZE` executam a consulta; SQL Server: `SET STATISTICS IO, TIME ON` com a consulta; Oracle: só rodando de verdade).
3. Volume das tabelas pelas estatísticas do dicionário, não por `COUNT(*)`.

## 2. O que procurar no plano

- Varredura completa (`TABLE ACCESS FULL`, `Seq Scan`, `SCAN`) numa tabela grande com filtro seletivo.
- Estimativa de linhas muito diferente da realidade → estatísticas velhas (Oracle `LAST_ANALYZED`; PostgreSQL `last_analyze`/`last_autoanalyze`; SQL Server `STATS_DATE`; MySQL `ANALYZE TABLE`, só a pedido).
- Junção em laço (`NESTED LOOPS`, `Nested Loop`) sobre muitas linhas; ordenação ou hash enormes (memória/temp).
- **Predicados que impedem o índice**: função na coluna (`TRUNC(data)`, `UPPER(nome)`, `TO_CHAR(...)`, `col + 0`), conversão implícita de tipo (texto comparado a número), `LIKE '%texto'`, `OR` entre colunas diferentes, `NOT IN` com subconsulta.
- `SELECT *` trazendo colunas largas (CLOB, texto grande) que ninguém usa.
- Subconsultas correlacionadas executadas linha a linha; `DISTINCT` escondendo junção errada (linhas multiplicadas).
- Paginação com `OFFSET` alto.

## 3. Confirmar a causa

- Índices existentes nas colunas de filtro e de junção (dicionário: `ALL_IND_COLUMNS`, `pg_indexes`, `PRAGMA index_list`).
- Seletividade das colunas (distintos e nulos pelas estatísticas).
- Tipos das colunas comparadas (conversões implícitas).

## 4. Propor — sem aplicar

- **Reescritas** (não alteram o banco): intervalo em vez de função na coluna (`d >= DATE '2026-10-01' AND d < DATE '2026-11-01'`); `EXISTS`/`NOT EXISTS` em vez de `IN`/`NOT IN`; `UNION ALL` no lugar de `OR` entre colunas; só as colunas necessárias; paginação por chave (`WHERE id > :ultimo`); tipos coerentes nas comparações.
- Compare o plano da versão reescrita com `bancos_plano` e mostre os dois ao usuário.
- **Índices e estatísticas alteram o banco**: escreva o `CREATE INDEX` / a coleta de estatísticas, explique o ganho e o custo (espaço, escrita mais lenta, travas durante a criação — Oracle `ONLINE`, PostgreSQL `CONCURRENTLY`, SQL Server `ONLINE = ON`; no MySQL o InnoDB cria a maioria sem travar a escrita) e **só execute se o usuário pedir**, por `bancos_executar`. Em produção, sugira fazer fora do horário de pico.
- Diga o que espera ganhar e como conferir depois (o plano novo).
