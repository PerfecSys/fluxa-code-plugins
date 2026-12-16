---
name: oracle
description: "SQL e PL/SQL do Oracle Database (12c a 23ai) — dialeto, datas, NULL, paginação, funções analíticas, dicionário de dados (ALL_*/USER_*), DDL com DBMS_METADATA, planos de execução e armadilhas. Use ao escrever, revisar, explicar ou otimizar SQL/PL-SQL numa conexão Oracle do editor."
description-en: "Oracle Database SQL and PL/SQL (12c to 23ai) — dialect, dates, NULL, pagination, analytic functions, data dictionary (ALL_*/USER_*), DDL with DBMS_METADATA, execution plans and pitfalls. Use when writing, reviewing, explaining or optimizing SQL/PL-SQL on one of the editor's Oracle connections."
when_to_use: "A conexão é Oracle, ou o usuário fala em Oracle, PL/SQL, package, procedure, trigger, sequence, ROWNUM, DUAL, NVL, DECODE, tablespace."
---

# Oracle

Sempre pelas ferramentas do editor e com as regras de `bancos:usar-bancos`.

## Dialeto

- **Limitar e paginar**: `FETCH FIRST 50 ROWS ONLY`; página: `ORDER BY id OFFSET 100 ROWS FETCH NEXT 50 ROWS ONLY` (sem `ORDER BY` a ordem não é garantida). `ROWNUM` só em bancos antigos (11g) — e é aplicado **antes** do `ORDER BY`, a não ser numa subconsulta.
- `''` **é NULL** em Oracle: `WHERE col = ''` nunca é verdadeiro; use `IS NULL`.
- `NOT IN (subconsulta)` que tenha um NULL não devolve nada — prefira `NOT EXISTS`.
- `NVL(a, b)`, `NVL2(a, se_nao_nulo, se_nulo)`, `COALESCE`, `DECODE(x, v1, r1, v2, r2, padrao)`, `CASE`.
- Concatenação `||`; `DUAL` para expressões sem tabela.
- **Datas**: `DATE` tem hora. Para um dia inteiro, use intervalo — `col >= DATE '2026-10-01' AND col < DATE '2026-11-01'` — em vez de `TRUNC(col) = ...` (que impede o índice). Literais `DATE 'AAAA-MM-DD'`, `TIMESTAMP 'AAAA-MM-DD HH24:MI:SS'`; `TO_DATE('20/10/2026','DD/MM/YYYY')`. `SYSDATE`/`SYSTIMESTAMP` (hora do servidor) × `CURRENT_DATE` (da sessão). `ADD_MONTHS`, `MONTHS_BETWEEN`, `LAST_DAY`, `EXTRACT(YEAR FROM d)`, `INTERVAL '7' DAY`.
- **Texto**: `VARCHAR2` até 4000 bytes (32767 com `MAX_STRING_SIZE=EXTENDED`); acentos ocupam mais de 1 byte. `UPPER`, `TRIM`, `SUBSTR`, `INSTR`, `REGEXP_LIKE`, `REGEXP_SUBSTR`, `LISTAGG(col, ', ' ON OVERFLOW TRUNCATE) WITHIN GROUP (ORDER BY col)`.
- Identificadores sem aspas viram MAIÚSCULAS; com aspas, diferenciam caixa (`"Nome"`). Bancos 12.2+: até 128 bytes.
- **Upsert**: `MERGE INTO alvo t USING (...) s ON (t.id = s.id) WHEN MATCHED THEN UPDATE SET ... WHEN NOT MATCHED THEN INSERT (...) VALUES (...)`.
- Chaves: `GENERATED ... AS IDENTITY` (12c+) ou `SEQUENCE` com `seq.NEXTVAL`.
- **Analíticas**: `ROW_NUMBER() OVER (PARTITION BY a ORDER BY b)`, `RANK`, `LAG/LEAD`, `SUM(x) OVER (...)`, `FIRST_VALUE`. Top-N por grupo: `ROW_NUMBER` numa subconsulta e `WHERE rn <= n`.
- Hierarquia: `START WITH ... CONNECT BY PRIOR` ou `WITH` recursivo.
- Pivot: `PIVOT (SUM(v) FOR coluna IN ('A' AS a, 'B' AS b))`.
- JSON (12c+): `JSON_VALUE(doc, '$.campo')`, `JSON_TABLE`, `JSON_OBJECT`.

## Dicionário de dados (pela bancos_consultar)

`USER_*` = do seu usuário; `ALL_*` = o que você enxerga (filtre `OWNER`); `DBA_*` e `V$*` em geral pedem privilégio — não conte com eles.

```sql
-- tabelas, linhas estimadas e frescor das estatísticas
SELECT table_name, num_rows, last_analyzed FROM all_tables WHERE owner = 'X' ORDER BY table_name;
-- colunas
SELECT column_name, data_type, data_length, data_precision, data_scale, nullable
  FROM all_tab_columns WHERE owner = 'X' AND table_name = 'T' ORDER BY column_id;
-- estatísticas por coluna (sem varrer a tabela)
SELECT column_name, num_distinct, num_nulls, histogram, last_analyzed
  FROM all_tab_col_statistics WHERE owner = 'X' AND table_name = 'T';
-- restrições (P chave, U única, R estrangeira, C check) e suas colunas
SELECT c.constraint_name, c.constraint_type, cc.column_name, r.table_name AS referencia
  FROM all_constraints c JOIN all_cons_columns cc ON cc.owner = c.owner AND cc.constraint_name = c.constraint_name
  LEFT JOIN all_constraints r ON r.owner = c.r_owner AND r.constraint_name = c.r_constraint_name
 WHERE c.owner = 'X' AND c.table_name = 'T' ORDER BY c.constraint_type, c.constraint_name, cc.position;
-- índices
SELECT i.index_name, i.uniqueness, ic.column_name, ic.column_position
  FROM all_indexes i JOIN all_ind_columns ic ON ic.index_owner = i.owner AND ic.index_name = i.index_name
 WHERE i.table_owner = 'X' AND i.table_name = 'T' ORDER BY i.index_name, ic.column_position;
-- comentários
SELECT comments FROM all_tab_comments WHERE owner = 'X' AND table_name = 'T';
SELECT column_name, comments FROM all_col_comments WHERE owner = 'X' AND table_name = 'T';
-- objetos inválidos, dependências, código-fonte
SELECT object_type, object_name FROM all_objects WHERE owner = 'X' AND status = 'INVALID';
SELECT name, type, referenced_name FROM all_dependencies WHERE owner = 'X' AND name = 'P';
SELECT line, text FROM all_source WHERE owner = 'X' AND name = 'PKG' AND type = 'PACKAGE BODY' ORDER BY line;
-- DDL de um objeto
SELECT DBMS_METADATA.GET_DDL('TABLE', 'T', 'X') FROM dual;
```

## Planos de execução

Use **`bancos_plano`** (o `EXPLAIN PLAN` grava na `PLAN_TABLE` e por isso não roda na `bancos_consultar`). Ela não executa o comando.

Ao ler: `TABLE ACCESS FULL` numa tabela grande com filtro seletivo (falta índice, ou o filtro não usa o índice); `Rows` estimado muito diferente do real (estatísticas velhas — veja `LAST_ANALYZED`); `NESTED LOOPS` sobre muitos registros (um `HASH JOIN` seria melhor); `SORT`/`HASH` grandes; filtros com função na coluna (`TRUNC(col)`, `UPPER(col)`, `TO_CHAR(col)`) e **conversão implícita** (coluna `VARCHAR2` comparada a número) que anulam índices.

Coletar estatísticas (`DBMS_STATS.GATHER_TABLE_STATS`) e criar índices **alteram** o banco: proponha e só faça a pedido, por `bancos_executar`.

## PL/SQL

- Em script (no editor e no `bancos_executar`), cada bloco termina numa linha só com `/`.
- Use variáveis de ligação, `BULK COLLECT`/`FORALL` para volume, trate exceções (`WHEN NO_DATA_FOUND`, `WHEN OTHERS THEN ... RAISE`); não faça `COMMIT` dentro de laços.
- O que o PL/SQL imprime com `DBMS_OUTPUT.PUT_LINE` volta no resultado da ferramenta, depois de "DBMS_OUTPUT:"
  (até 200 linhas por comando). Para devolver dados, prefira uma consulta: a saída é texto solto.
- `PRAGMA AUTONOMOUS_TRANSACTION` grava independentemente da transação de quem chama — leia o código antes de chamar algo assim.

## Transações

DDL faz commit implícito (antes e depois). `SELECT ... FOR UPDATE` trava linhas (não funciona na `bancos_consultar`, que é somente leitura). Na `bancos_executar`, os comandos rodam juntos: commit se todos derem certo, rollback se algum falhar — exceto o que um DDL já tiver gravado.
