# Fluxa Code — as extensões grátis

*Read it in [English](README.md).*

As extensões do [Fluxa Code](https://github.com/PerfecSys/fluxa-code) que qualquer um pode usar. O
editor vem sem elas: cada um instala as que quiser, cada uma na sua versão.

| Extensão | Id | O que traz |
|---|---|---|
| Documentos | `documentos` | qualquer `.md` como página de processador de texto, com o corretor; `.docx` de ida e volta |
| Leitura | `leitura` | um modo de leitura para dislexia em qualquer `.md` (precisa da Documentos) |
| Bíblia | `biblia` | traduções abertas, o interlinear hebraico e grego, referências cruzadas, notas de estudo |
| Bancos de dados | `bancos` | Oracle, PostgreSQL, MySQL/MariaDB, SQL Server e SQLite |
| Claude Code | `claude-code` | o seu Claude Code, no painel à direita |
| Codex | `codex` | o seu Codex, ao lado dele |
| LM Studio | `lm-studio` | um modelo local no LM Studio |

![Um documento Markdown no editor visual](docs/screenshots/document.png)

## Instalando

Cada versão de uma extensão é uma [release deste repositório](https://github.com/PerfecSys/fluxa-code-plugins/releases), com o `.zip` dela: baixe e, no
Fluxa Code, *Configurações → Extensões → Instalar de um .zip*; depois feche e abra o editor.

Numa empresa com o Fluxa Enterprise, cada pessoa as instala em *Configurações → Extensões →
Disponíveis*, com o usuário dela no Portal.

## Os assistentes

O Claude Code e o Codex são os **seus**: o editor não tem chave de API e usa a sua instalação, o seu
login e o seu plano. Ler dentro do projeto roda sozinho; editar e rodar comandos pede licença, com o
diff ou o comando na frente.

Cada extensão em detalhe: [docs/extensions.pt-BR.md](docs/extensions.pt-BR.md).

## Licença

Apache License 2.0 ([LICENSE](LICENSE), [NOTICE](NOTICE)); as obras de terceiros que elas levam:
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
