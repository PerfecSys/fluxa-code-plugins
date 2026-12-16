---
name: documentar-esquema
description: "Roteiro para documentar um esquema ou um conjunto de tabelas de um banco pelo editor — tabelas, colunas, tipos, chaves, relações, índices, views, comentários e um diagrama ER em Mermaid — em Markdown, lendo só o dicionário de dados. Use quando o usuário pedir documentação, dicionário de dados, modelo ou diagrama do banco."
description-en: "A script to document a schema or a set of tables of a database through the editor — tables, columns, types, keys, relations, indexes, views, comments and an ER diagram in Mermaid — in Markdown, reading only the data dictionary. Use when the user asks for documentation, a data dictionary, a model or a diagram of the database."
when_to_use: "'documente o banco', 'dicionário de dados', 'diagrama das tabelas', 'modelo ER', 'como as tabelas se relacionam'."
---

# Documentar um esquema

Só leitura (`bancos_estrutura`, `bancos_consultar` no dicionário). As consultas de cada banco estão em `bancos:oracle`, `bancos:postgres`, `bancos:mysql`, `bancos:sqlserver` e `bancos:sqlite`.

## 1. Combinar o escopo

Pergunte, se não estiver claro: o esquema inteiro ou só algumas tabelas? Onde salvar? **Só grave arquivo se o usuário pedir** — sugira `docs/banco/<esquema>.md` no projeto. Esquemas grandes: proponha documentar por grupos.

## 2. Coletar (do dicionário, nunca dos dados)

- Tabelas e views, com linhas estimadas e comentários.
- Colunas: ordem, tipo, tamanho, NOT NULL, padrão, comentário.
- Chave primária, únicas, checks, **estrangeiras** (de → para) e índices.
- Views: a consulta que as define. Objetos de código (procedures, packages, triggers) — só os nomes e o que fazem, se pedido.

Não inclua amostras de dados (podem ter dados pessoais). Se precisar ilustrar um valor, use exemplos inventados.

## 3. Escrever (Markdown)

````markdown
# Esquema LOJA — dicionário de dados
Gerado em 20/10/2026 a partir do dicionário do banco (conexão "loja", Oracle 23ai).

## Visão geral
O que o esquema guarda, os grupos de tabelas e o diagrama.

```mermaid
erDiagram
    TB_BENEFICIARIO ||--o{ TB_ADESAO : "id_beneficiario"
    TB_PROGRAMA ||--o{ TB_ADESAO : "id_programa"
```

## TB_ADESAO
Adesão de um beneficiário a um programa. (~640 mil linhas)

| Coluna | Tipo | Nulo | Chave | Descrição |
|---|---|---|---|---|
| ID_ADESAO | NUMBER(19) | não | PK | |
| ID_BENEFICIARIO | NUMBER(19) | não | FK → TB_BENEFICIARIO | |

Índices: PK_ADESAO (ID_ADESAO), UQ_ADESAO_CARTAO (CARTAO, único).
````

- Escreva no idioma do pedido (títulos e cabeçalhos das tabelas também): o modelo acima está em português só como exemplo.
- Use os comentários do banco como descrição. O que você **deduzir** pelo nome ou pelo uso, marque como "(inferido)" — não apresente suposição como fato.
- No diagrama Mermaid, só relações que existem como chave estrangeira (ou marque as inferidas com outro rótulo).
- Termine com o que falta no banco: tabelas sem chave primária, chaves estrangeiras sem índice, colunas sem comentário — como sugestões, sem executar nada.
