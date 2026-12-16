---
name: mysql
description: "SQL do MySQL e do MariaDB — dialeto (LIMIT, crases, aspas, ON DUPLICATE KEY, JSON, datas), bancos como esquemas, catálogo (information_schema, SHOW), estatísticas, DDL com SHOW CREATE, EXPLAIN, rotinas com DELIMITER e armadilhas. Use ao escrever, revisar, explicar ou otimizar SQL numa conexão MySQL/MariaDB do editor."
description-en: "MySQL and MariaDB SQL — dialect (LIMIT, backticks, quotes, ON DUPLICATE KEY, JSON, dates), databases as schemas, catalog (information_schema, SHOW), statistics, DDL with SHOW CREATE, EXPLAIN, routines with DELIMITER and pitfalls. Use when writing, reviewing, explaining or optimizing SQL on one of the editor's MySQL/MariaDB connections."
when_to_use: "A conexão é MySQL ou MariaDB, ou o usuário fala em MySQL, MariaDB, InnoDB, AUTO_INCREMENT, crases, phpMyAdmin, Workbench."
---

# MySQL e MariaDB

Sempre pelas ferramentas do editor e com as regras de `bancos:usar-bancos`.

## Dialeto

- **Bancos são os esquemas**: `banco.tabela`. Sem prefixo vale o banco da conexão (`DATABASE()`). A árvore do editor mostra cada banco como um esquema.
- **Limitar e paginar**: `LIMIT 50`, `LIMIT 50 OFFSET 100` (com `ORDER BY`; em páginas profundas prefira `WHERE id > ultimo_id`).
- Nomes entre crases: `` `nome com espaço` ``. Aspas duplas são **texto**, como as simples (a não ser com `ANSI_QUOTES`). Dentro de texto vale `\'` e `\\`.
- Comentários: `-- ` (com espaço depois), `#` e `/* */`.
- Comparação de texto em geral **não diferencia caixa nem acento** (collation `utf8mb4_0900_ai_ci`); para diferenciar, `COLLATE utf8mb4_bin` ou `BINARY col = 'x'`.
- Booleano é `TINYINT(1)`: `true` = 1. `IFNULL(a, b)`, `IF(cond, a, b)`, `COALESCE`.
- Texto: `CONCAT`, `CONCAT_WS`, `GROUP_CONCAT(col ORDER BY col SEPARATOR ', ')` (cortado em `group_concat_max_len`), `REGEXP`.
- **Datas**: `NOW()`, `CURDATE()`, `DATE_FORMAT(d, '%d/%m/%Y')`, `STR_TO_DATE('01/10/2026', '%d/%m/%Y')`, `d + INTERVAL 7 DAY`, `DATE_SUB`, `TIMESTAMPDIFF(DAY, a, b)`. `TIMESTAMP` converte para o fuso da sessão; `DATETIME` não. Para um dia: `d >= '2026-10-01' AND d < '2026-10-02'`.
- **Upsert**: `INSERT ... ON DUPLICATE KEY UPDATE col = VALUES(col)` (MySQL 8.0.20+: `AS novo ... col = novo.col`). `INSERT IGNORE` engole erros — evite.
- JSON: `doc->'$.campo'` (JSON), `doc->>'$.campo'` (texto), `JSON_EXTRACT`, `JSON_TABLE`.
- Analíticas (`ROW_NUMBER() OVER (...)`, `LAG/LEAD`) e `WITH` existem desde o MySQL 8.0 / MariaDB 10.2.
- `UPDATE`/`DELETE` com `LIMIT` e com `JOIN` são válidos.

## Catálogo (pela bancos_consultar)

```sql
-- tabelas, linhas estimadas e tamanho (sem varrer)
SELECT table_name, engine, table_rows AS linhas_estimadas,
       ROUND((data_length + index_length) / 1024 / 1024, 1) AS mb, update_time
  FROM information_schema.tables WHERE table_schema = DATABASE() AND table_type = 'BASE TABLE'
 ORDER BY data_length + index_length DESC;
-- colunas
SELECT column_name, column_type, is_nullable, column_default, column_key, extra, column_comment
  FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = 't' ORDER BY ordinal_position;
-- índices (cardinalidade é estimativa)
SELECT index_name, non_unique, seq_in_index, column_name, cardinality
  FROM information_schema.statistics WHERE table_schema = DATABASE() AND table_name = 't'
 ORDER BY index_name, seq_in_index;
-- chaves estrangeiras
SELECT constraint_name, column_name, referenced_table_name, referenced_column_name
  FROM information_schema.key_column_usage
 WHERE table_schema = DATABASE() AND table_name = 't' AND referenced_table_name IS NOT NULL;
-- views e rotinas
SELECT table_name, view_definition FROM information_schema.views WHERE table_schema = DATABASE();
SELECT routine_name, routine_type FROM information_schema.routines WHERE routine_schema = DATABASE();
SELECT VERSION(), DATABASE(), CURRENT_USER(), @@transaction_isolation;
```

O DDL pronto: `SHOW CREATE TABLE t`, `SHOW CREATE VIEW v`, `SHOW CREATE PROCEDURE p` (são leituras). `SHOW INDEX FROM t` e `SHOW TABLE STATUS` também.

## Planos de execução

`bancos_plano` dá o `EXPLAIN FORMAT=TREE` **sem executar**. `EXPLAIN ANALYZE` pela `bancos_consultar` **executa** a consulta: só com licença do usuário.

Ao ler: `Table scan` numa tabela grande com filtro seletivo, `rows` estimadas muito longe do real (rode `ANALYZE TABLE` só a pedido — ele altera estatísticas), `Using filesort` / `Using temporary` em resultados grandes, função na coluna do filtro, `LIKE '%texto'`, conversão de tipo implícita (comparar texto com número desliga o índice).

## Rotinas (procedures, funções, gatilhos)

Num script, uma rotina vai entre linhas `DELIMITER`, como no cliente `mysql`:

```sql
DELIMITER $$
CREATE PROCEDURE p_exemplo()
BEGIN
  SELECT 1;
END$$
DELIMITER ;
```

Mande assim mesmo pela `bancos_executar`. Chame com `CALL p_exemplo();`.

## Transações

**DDL faz commit implícito** (inclusive do que estiver pendente) e não volta no rollback. Só tabelas InnoDB têm transação. O isolamento padrão é `REPEATABLE READ`: dentro de uma transação, as leituras veem o banco como estava na primeira — o editor encerra a transação depois de só ler, para a próxima leitura ver o que é novo.
