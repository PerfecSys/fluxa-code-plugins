---
name: usar-bancos
description: "Regras de segurança e o roteiro para usar os bancos de dados do Fluxa Code (Oracle, PostgreSQL, MySQL/MariaDB, SQL Server, SQLite) pelas ferramentas mcp__editor__bancos_* — consultar, analisar, explicar ou alterar dados e estrutura. Use SEMPRE antes de mexer em qualquer banco pelo editor."
description-en: "The safety rules and the script for using the Fluxa Code's databases (Oracle, PostgreSQL, MySQL/MariaDB, SQL Server, SQLite) through the mcp__editor__bancos_* tools — querying, analyzing, explaining or changing data and structure. ALWAYS use it before touching any database through the editor."
when_to_use: "O usuário pede para consultar, analisar, comparar, corrigir, carregar, migrar ou apagar dados; para ver tabelas ou colunas; para otimizar uma consulta; ou cita uma conexão, tabela, esquema, SQL, PL/SQL."
---

# Bancos de dados no Fluxa Code — com segurança

O editor guarda as conexões e as senhas; você trabalha **só** pelas ferramentas dele:

| Ferramenta | O que faz | Pede licença? |
|---|---|---|
| `bancos_conexoes` | lista as conexões (nome, banco, se a senha está guardada) | não |
| `bancos_estrutura` | esquemas → tabelas/views → colunas (tipo, NOT NULL, chave) | não |
| `bancos_consultar` | só leitura (SELECT, WITH, EXPLAIN…), numa transação **somente leitura**, desfeita no fim; 100 linhas por padrão, até 1000 com `linhas`; células cortadas em 300 caracteres | não |
| `bancos_plano` | o plano de execução de um comando, **sem executá-lo** | não |
| `bancos_executar` | tudo que altera (INSERT, UPDATE, DELETE, MERGE, DDL, PL/SQL); o usuário vê o SQL e aprova; commit se tudo der certo, rollback se algo falhar | **sim, sempre** |

Você usa uma conexão sua, separada da do usuário no editor (a transação aberta dele continua dele).

## Roteiro

1. `bancos_conexoes` → escolha a conexão pelo nome. Se a senha não está guardada, peça ao usuário para conectar nela na aba **Bancos** e tente de novo.
2. `bancos_estrutura` para ver o que existe antes de escrever SQL — não invente nomes de tabela ou coluna.
3. Consultas pequenas e limitadas; mostre ao usuário o SQL que usou.
4. Para entender desempenho, `bancos_plano` — nunca rode uma consulta pesada só para medir tempo.

## Regras de segurança (não negociáveis)

1. **Só altere quando o usuário pediu a alteração nesta conversa.** Pedir para analisar, conferir ou "ver o que há de errado" **não** autoriza corrigir. Descreva a correção e pergunte.
2. **Antes de UPDATE, DELETE ou MERGE**: rode um `SELECT COUNT(*)` com o mesmo `WHERE` (e uma amostra pequena) e diga quantas linhas serão afetadas. Nunca UPDATE/DELETE sem `WHERE`, a não ser que o usuário peça a tabela inteira com todas as letras.
3. **DROP, TRUNCATE, ALTER, RENAME, GRANT, REVOKE, PURGE, FLASHBACK**: só a pedido explícito, dizendo o que se perde. No **Oracle e no MySQL, DDL faz commit implícito** — inclusive do que estiver pendente — e não há rollback.
4. `bancos_executar` grava (commit) quando tudo dá certo: **não existe desfazer depois**. Se a mudança for grande ou arriscada, proponha antes uma cópia de segurança (`CREATE TABLE x_bkp AS SELECT ...`, que também precisa de aprovação).
5. Um objetivo por execução. Não "aproveite" para mudar outra coisa que não foi pedida.
6. **Nunca acesse o banco por fora**: nada de sqlplus, sqlcl, psql, mysql, sqlcmd, sqlite3, scripts Python/Node/Java pelo terminal, nem senhas em comandos, arquivos ou mensagens. Se as ferramentas não bastam, diga ao usuário.
7. **Produção**: se o nome da conexão sugere produção (prod, prd, produção, live), avise antes de qualquer coisa pesada e redobre o cuidado; prefira estatísticas do dicionário a varrer tabelas.
8. **Funções e procedures do usuário**: não as chame dentro de consultas sem ler o código antes — no Oracle, uma função com `PRAGMA AUTONOMOUS_TRANSACTION` grava mesmo numa transação somente leitura. Pacotes que mudam estado (`DBMS_STATS.GATHER_*`, `DBMS_SCHEDULER`, `DBMS_JOB`, `UTL_FILE`, `UTL_HTTP`, `DBMS_PIPE`…) só por `bancos_executar`, a pedido.
9. **Desempenho**: limite sempre o resultado (`FETCH FIRST n ROWS ONLY` no Oracle, `LIMIT n` no PostgreSQL/MySQL/SQLite, `TOP (n)` no SQL Server). Em tabelas grandes, use as estatísticas do dicionário em vez de `COUNT(*)` total. No PostgreSQL e no MySQL, `EXPLAIN ANALYZE` **executa** a consulta: só com licença em consultas pesadas.
10. **Dados pessoais (LGPD)**: não despeje CPF, RG, e-mail, telefone, endereço ou nomes em massa na conversa. Para analisar, prefira contagens e agregados; se precisar mostrar exemplos, poucos e mascarados (`529.***.***-25`, `j***@exemplo.com`).
11. Não grave resultados em arquivos do projeto (CSV, JSON, relatórios) sem o usuário pedir — e diga onde gravou.
12. Na dúvida sobre o impacto de um comando, **pergunte**.

## Dialetos e receitas

Para o SQL de cada banco, use as skills `bancos:oracle`, `bancos:postgres`, `bancos:mysql`, `bancos:sqlserver` e `bancos:sqlite`. Para tarefas comuns: `bancos:analisar-tabela`, `bancos:consulta-lenta`, `bancos:documentar-esquema`.
