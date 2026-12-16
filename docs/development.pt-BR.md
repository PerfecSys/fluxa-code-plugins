# As extensões: desenvolvimento

*Read it in [English](development.md).*

## Desenvolvimento

O repositório do Fluxa Code (`fluxa-code`) fica ao lado deste, ou `FLUXA_CODE` diz onde: as extensões
rodam dentro dele, nos testes como no editor.

```bash
uv sync --group dev
uv run python -m pytest plugins -q          # os testes de cada extensão
uv run python -m pytest tests/e2e -q        # no editor, num navegador de verdade
uv run python ../fluxa-code/scripts/check_i18n.py plugins   # toda mensagem nos dois idiomas
cd ../fluxa-code && CE_BUILTIN_PLUGINS_DIR=../fluxa-code-plugins/plugins uv run python desktop.py --server-only
```

O Claude Code e o Codex dos testes são dublês (`plugins/claude-code/test_fake_claude.py`,
`plugins/codex/test_fake_codex.py`): não gastam o seu plano. Os testes no navegador precisam do
Chromium do Playwright uma vez (`uv run python -m playwright install chromium`).

O banco da Bíblia não fica no git: `python3 scripts/build_bible_data.py --download --pack` monta ele a
partir das fontes abertas (`data/biblia.sqlite` para desenvolver, o `.xz` para o `.zip`). As
bibliotecas entram por Python, sem npm: `scripts/vendor_book_libs.py` (ProseMirror, markdown-it),
`vendor_book_fonts.py` (as fontes dos documentos), `vendor_reading_fonts.py` (as do modo leitura) e
`vendor_sql_libs.py` (sql-formatter). `scripts/package_plugins.py [id…]` monta os `.zip` em `dist/`.

De um clone deste repositório, ao lado do Fluxa Code: `../fluxa-code/scripts/install_plugin.sh bancos`.

## Publicando uma versão de uma extensão

1. A versão no `plugin.json` dela (e `fluxaCode`/`requires`, se agora precisar de mais novas), num commit.
2. `git tag -a bancos-v1.0.1 -m "Bancos 1.0.1"` e `git push origin bancos-v1.0.1` — a tag tem que bater
   com a versão daquela extensão, senão a rotina para.
3. *Actions → Release* monta o `.zip` dela (o da Bíblia com o banco, a partir das fontes abertas),
   confere que o Fluxa Code carrega a extensão e deixa um **rascunho** de release com ele e o SHA-256,
   publicado à mão.
