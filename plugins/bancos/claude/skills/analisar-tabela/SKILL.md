---
name: analisar-tabela
description: "Roteiro para analisar (perfilar) uma tabela de banco pelo editor — tamanho, colunas, nulos, valores distintos, faixas, valores mais comuns, duplicados, órfãos, datas e formatos suspeitos, chaves e índices — sem alterar nada e protegendo dados pessoais. Use quando o usuário pedir para analisar, conhecer, avaliar a qualidade ou 'ver o que tem' numa tabela."
description-en: "A script to analyze (profile) a database table through the editor — size, columns, nulls, distinct values, ranges, most common values, duplicates, orphans, dates and suspicious formats, keys and indexes — changing nothing and protecting personal data. Use when the user asks to analyze, get to know, assess the quality of or 'see what is in' a table."
when_to_use: "'analise a tabela X', 'o que tem nessa tabela', 'qualidade dos dados', 'perfil dos dados', 'tem duplicado?', 'tem dado errado?'."
---

# Analisar uma tabela

Só leitura: `bancos_estrutura`, `bancos_consultar` e `bancos_plano`. Achou um problema? **Descreva e sugira** — corrigir só se o usuário pedir (regras em `bancos:usar-bancos`). O SQL de cada banco está em `bancos:oracle`, `bancos:postgres`, `bancos:mysql`, `bancos:sqlserver` e `bancos:sqlite`.

## 1. Estrutura e tamanho

1. `bancos_estrutura` com a tabela: colunas, tipos, NOT NULL, chave.
2. Restrições (chave, únicas, estrangeiras, checks), índices e comentários pelo dicionário.
3. Tamanho **pelas estatísticas primeiro** (Oracle `ALL_TABLES.NUM_ROWS` e `LAST_ANALYZED`; PostgreSQL `pg_class.reltuples`; MySQL `information_schema.tables.table_rows`; SQL Server `sys.partitions.rows`); `COUNT(*)` só se a tabela for pequena (até alguns milhões de linhas) ou o usuário concordar.

## 2. Perfil das colunas

Uma consulta só, com agregados — nunca linha por linha:

```sql
SELECT COUNT(*) AS linhas,
       COUNT(col) AS preenchidos,            -- nulos = linhas - preenchidos
       COUNT(DISTINCT col) AS distintos,
       MIN(col) AS minimo, MAX(col) AS maximo
  FROM esquema.tabela
```

- Tabela grande: use as estatísticas do dicionário (Oracle `ALL_TAB_COL_STATISTICS`: `NUM_DISTINCT`, `NUM_NULLS`; PostgreSQL `pg_stats`: `null_frac`, `n_distinct`, `most_common_vals`) ou uma amostra — Oracle `FROM t SAMPLE (1)`, PostgreSQL `FROM t TABLESAMPLE SYSTEM (1)` — e diga que é estimativa.
- Para colunas de poucos valores (status, tipo, UF, canal), os mais comuns:
  `SELECT col, COUNT(*) AS n FROM t GROUP BY col ORDER BY n DESC` + limite de 10–20 linhas.

## 3. Qualidade — o que procurar

- **Nulos** em colunas que deveriam ser obrigatórias (pelo nome e pelo uso).
- **Duplicados** em candidatas a chave: `GROUP BY col HAVING COUNT(*) > 1` (com limite).
- **Órfãos**: valor de "chave estrangeira" sem o pai — `LEFT JOIN pai p ON p.id = f.pai_id WHERE f.pai_id IS NOT NULL AND p.id IS NULL` (conte; mostre poucos).
- Colunas que parecem chave estrangeira mas **sem restrição** declarada.
- **Datas** impossíveis: no futuro, antes de 1900, fim antes do início.
- **Números** fora da faixa: negativos onde não cabem, zeros suspeitos, outliers (compare com média e percentis).
- **Texto**: espaços nas pontas (`col <> TRIM(col)`), caixa misturada, vazios, formatos fora do padrão (CPF com 11 dígitos, CEP com 8, e-mail com `@`).
- Valores "coringa": `'N/A'`, `'-'`, `'0'`, `'1900-01-01'`.
- Índices que faltam para os filtros e junções mais óbvios (colunas de chave estrangeira sem índice).

## 4. Relatório para o usuário

- Visão geral (linhas, tamanho, frescor das estatísticas, chaves e relações).
- Uma tabela por coluna: tipo, % nulos, distintos, mínimo/máximo ou os mais comuns.
- Achados, do mais grave ao menos grave, cada um com **a consulta que o mostra** e quantas linhas afeta.
- Sugestões (constraint, índice, limpeza) como texto e SQL **não executado**, avisando o que alteraria.
- **Dados pessoais** (CPF, e-mail, telefone, nome, endereço): só contagens e agregados; exemplos, poucos e mascarados.
- Não grave o relatório em arquivo se o usuário não pediu.
