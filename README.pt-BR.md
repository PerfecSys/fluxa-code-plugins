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

## Instalando

Cada versão de uma extensão é uma release deste repositório, com a tag `<id>-vX.Y.Z` (`bancos-v1.0.0`)
e o `.zip` dela: baixe e, no Fluxa Code, *Configurações → Extensões → Instalar de um .zip*; depois
feche e abra o editor. O `plugin.json` dela diz com que versões do Fluxa Code ela funciona
(`fluxaCode`) e das extensões de que precisa (`requires`): o editor recusa a feita para outra versão
dele, e a que tem uma dependência faltando ou antiga demais mostra o motivo em *Extensões*.

Numa empresa com o Fluxa Enterprise, a TI põe as extensões no Portal da empresa, e cada pessoa as
instala em *Configurações → Extensões → Disponíveis*, com o usuário dela no Portal: o editor escolhe a
versão que combina com ele e instala antes o que ela precisa.

De um clone deste repositório, ao lado do Fluxa Code: `../fluxa-code/scripts/install_plugin.sh bancos`.

![Um documento Markdown no editor visual](docs/screenshots/document.png)

## Documentos

O texto fica em Markdown — o Claude Code lê, edita e mostra o diff — e o editor o mostra como uma
página de Word. É a extensão **Documentos** (`plugins/documentos`).

- **Visual / Markdown**: todo `.md` tem os dois modos no cabeçalho; o editor lembra o último de cada
  arquivo. Estilos (Ctrl+Alt+1…3 títulos, Ctrl+Alt+0 texto), Ctrl+B/I, Ctrl+E centraliza, Ctrl+R à
  direita, Ctrl+Enter quebra de página, Ctrl+Alt+F nota de rodapé, Shift+Enter quebra de linha; `- `
  no começo vira travessão, `--` vira —, aspas ficam curvas. Imagens coladas vão para `imagens/` ao lado.
- **Buscar e substituir**: `Ctrl+F` / `Ctrl+H`, F3 para a próxima; aspas e travessões casam com a
  forma tipográfica.
- **Zoom**: `Ctrl` + rodinha do mouse amplia ou reduz a página (50% a 200%); o número na barra volta
  a 100%.
- **Fonte de um trecho**: a lista de fontes da barra, como num processador de texto — as que vêm com
  a extensão (Literata, EB Garamond, manuscritas, máquina de escrever: vão embutidas no PDF) e as
  instaladas no Windows (menos as variáveis, que a gráfica recusa). No arquivo:
  `[trecho]{fonte="Gloria Hallelujah"}`; sai no PDF e no Word.
- **Ortografia**: corretor próprio com o dicionário pt-BR do LibreOffice (não depende do Windows ter
  português) — também na caixa do Claude Code. Clique direito traz sugestões, *Adicionar ao
  dicionário* (o `dicionario.txt` da pasta, se ela tiver um; senão o seu, ao lado do config) e
  *Ignorar*; F7 vai ao próximo erro.
- **Word**: clicar num `.docx` na árvore oferece *Editar aqui* — o texto vira um `.md` ao lado (com
  negrito, itálico, títulos, listas, notas de rodapé e imagens) e o `.docx` não muda — ou *Abrir no
  Word*. O botão **Word** do cabeçalho grava o documento como `.docx` ao lado dele (pergunta antes de
  substituir um que já exista). Tabelas, cores e fontes do Word não entram.

## Leitura (dislexia)

Um modo de leitura para quem tem dislexia, como a extensão **Leitura** (`plugins/leitura`). Em qualquer `.md`, o botão **Leitura** do cabeçalho abre uma coluna ao lado com o texto
posto para ler com facilidade — a pessoa edita de um lado e lê do outro, ou esconde o editor.

- **O que a pesquisa mostra que ajuda** e vem ligado por padrão: letras mais espaçadas (o efeito mais
  medido), entrelinha de 1,8, linhas curtas (65 caracteres), texto alinhado à esquerda, fundo creme sem
  brilho com texto escuro mas não preto, itálico mostrado como negrito e uma **régua de leitura** que
  anda pelo teclado (↓ ↑ ou Espaço pulam de linha, um clique põe na linha) e esmaece o resto.
- **Ajustes** (o controle deslizante da barra): fonte — Atkinson Hyperlegible, Lexend, OpenDyslexic ou
  a do sistema —, tamanho, espaço entre letras e entre palavras, entrelinha, largura da linha, fundo
  (creme, amarelo, azul, verde, cinza, escuro, branco), **sílabas em cores alternadas** (divisão
  silábica do português por regras) e vogais em destaque. Tudo fica guardado e vale em todo documento.
- **Ler em voz alta** (▶): as vozes do sistema (as do Windows no exe), com a palavra sendo lida
  destacada e a régua acompanhando; o idioma da leitura (o do editor, a menos que se escolha outro —
  um livro em português num editor em inglês escolhe português uma vez), voz e velocidade nos ajustes,
  que avisam quando o Windows não tem voz naquele idioma (*Configurações → Hora e idioma → Fala →
  Adicionar vozes*); clique duplo num parágrafo lê a partir dele; pausar e parar.
- **Vozes neurais** (opcional, no Windows): com o ambiente que `vozes\instalar.ps1` (na pasta da
  extensão: `%APPDATA%\FluxaCode\plugins\leitura`) cria em `%USERPROFILE%\fluxa-vozes` (o Python 3.12 com o Kokoro, o Piper e os modelos, cerca de
  1 GB, tudo na máquina), a lista de vozes ganha **Kokoro · Alex**, **Kokoro · Dora** e
  **Piper · Faber**, em português. Elas leem frase por frase — a próxima é feita enquanto esta toca —,
  com a palavra destacada pelo tempo que a própria voz dá. O programa delas (`vozes/vozes.py`) roda à
  parte, no Python desse ambiente, e não entra no editor: o Piper e o espeak-ng são GPL. Sem o
  ambiente, ficam as vozes do sistema.

## Bíblia

A Bíblia dentro do editor, para ler e estudar, como a extensão **Bíblia** (`plugins/biblia`) —
e com o Claude Code lendo as mesmas fontes.

- **Textos abertos**, todos de domínio público ou Creative Commons: em inglês a Berean Standard
  Bible (a principal), World English Bible, King James, unfoldingWord Literal e Simplified Text; em
  português a Bíblia Literal Aberta (ULB, a principal) e a Bíblia Livre. Nada de tradução com
  direitos autorais embarcada; cada fonte com a licença no painel.
- **A aba Bíblia**: uma caixa que aceita referência (`Jo 3:16`, `Salmo 23`, `John 3:16`) ou
  palavras para buscar (sem ligar para acentos; `"frase entre aspas"`), os livros e os capítulos.
  O texto abre numa coluna ao lado do editor, com letra ajustável e uma tradução paralela.
- **Cada versículo abre** para o **original**: cada palavra do hebraico ou do grego com
  transliteração, análise morfológica, número de Strong e o sentido (as tabelas da BSB); clicar numa
  palavra traz o **verbete de Strong** com definição, derivação, ocorrências e os sentidos mais
  comuns. Mais as **referências cruzadas** (OpenBible.info), as **notas de estudo** e as
  **perguntas** da unfoldingWord (em português quando há; senão em inglês).
- **Copiar** o versículo como citação em Markdown, ou **inserir no documento** aberto.
- **Estudos**: *Bíblia: novo estudo…* cria um `.md` em `estudos/` a partir de um modelo em seis
  passos (observação, contexto, as palavras no original, paralelos, interpretação, aplicação), já
  com a passagem citada, aberto no editor visual — e legível no modo Leitura.
- **Claude Code**: as ferramentas `biblia_passagem`, `biblia_buscar`, `biblia_original`,
  `biblia_lexico`, `biblia_referencias`, `biblia_notas` e `biblia_termo` (todas só de leitura) e a
  skill `estudo-biblico`, com o método e as regras: cita pela ferramenta e nunca de memória, olha o
  original antes de dizer o que uma palavra significa, apresenta as leituras das tradições sem
  decidir, fecha com as fontes. Comandos `/biblia:estudo`, `/biblia:devocional`, `/biblia:perguntas`,
  `/biblia:esboco` e `/biblia:palavra` (e `/biblia:study`, `devotional`, `questions`, `outline`,
  `word` em inglês).
- **Os dados** (`plugins/biblia/data/biblia.sqlite`, 235 MB; 49 MB comprimido) não ficam no Git:
  `uv run python scripts/build_bible_data.py --src <pasta com as fontes> --download --pack` baixa
  as fontes abertas que faltam (as URLs estão no script) e monta o banco. O pacote leva o `.xz`, que o editor
  descompacta na primeira vez para a pasta do usuário.

## Bancos de dados

- **Conexões** (aba *Bancos*, o ícone de banco): Oracle (modo *thin*, sem instalar o Oracle Client;
  servidor/porta/serviço ou a string TNS/EZConnect), PostgreSQL, MySQL/MariaDB, SQL Server e SQLite —
  todos com drivers em Python puro, dentro do exe. Cada uma é **do projeto**
  (`.fluxa-code/bancos.json`, sem senha — dá para versionar) ou **global** (vale em qualquer pasta).
  *Testar* conecta antes de salvar.
- **Senhas**: nunca vão para o navegador nem ficam em texto. Ficam criptografadas na pasta do usuário
  (`bancos-senhas.json`, ao lado do `config.json`), com uma chave só do usuário (`bancos.key`; no
  Windows, ainda selada com o login do Windows). Num editor servido pela web, a chave pode vir da
  variável `CE_BANCOS_KEY`. Ou a conexão pede a senha a cada vez.
- **Estrutura**: esquemas → tabelas/views → colunas (com a chave marcada), lidos ao abrir; o ▶ de uma
  tabela mostra os dados; clique duplo põe o nome no `.sql` aberto.
- **Consultas**: todo `.sql` ganha embaixo a barra da conexão e os resultados. `Ctrl+Enter` executa o
  comando do cursor (ou a seleção); `Ctrl+Shift+Enter`, o arquivo todo, comando por comando. No
  Oracle, blocos PL/SQL terminam numa linha só com `/`, como no SQL Developer, e o que eles imprimem
  (`DBMS_OUTPUT`) aparece sob o resultado. No SQL Server, uma linha `GO` separa lotes, e um lote com
  variáveis ou controle de fluxo (`DECLARE @x`, `IF`, `BEGIN … END`) vai inteiro, como no SSMS — cada
  `SELECT` dele numa aba, e o `PRINT` sob o resultado. No MySQL, rotinas vão entre linhas
  `DELIMITER $$` e `DELIMITER ;`, como no cliente `mysql`. *Nova consulta* (na
  conexão, ou *Abrir SQL* no botão direito da árvore) abre `.fluxa-code/consultas/<conexão>.sql`; numa
  tabela, *Abrir SQL com o SELECT* já escreve o `SELECT * FROM` dela, pronto para o `Ctrl+Enter`.
- **Autocompletar**: depois de `FROM`/`JOIN` vêm as tabelas e views; depois de `apelido.`, as colunas
  daquela tabela (com o tipo); depois de `ESQUEMA.`, as tabelas dele; no resto, as colunas das tabelas do
  comando — mesmo as do `FROM` que vem depois do cursor —, as funções do dialeto e as palavras do SQL.
  Abre sozinho ao digitar (ou com `Ctrl+Espaço`); a conexão abre sozinha só quando a senha está guardada.
- **Formatar** (`Shift+Alt+F`, o botão no cabeçalho ou o botão direito): cada comando pelo
  [sql-formatter](https://github.com/sql-formatter-org/sql-formatter), no dialeto da conexão do arquivo;
  com uma seleção, só ela. Os blocos PL/SQL passam por um indentador próprio, que só refaz o recuo e a
  caixa das palavras; gatilhos do SQLite, rotinas do MySQL, lotes inteiros do SQL Server, comentários,
  `;` e as linhas `/` e `GO` ficam como estão. As opções (estilo padrão, tabular ou *rio*, recuo, maiúsculas de palavras-chave, funções, tipos
  e nomes, onde fica o AND/OR…) ficam em *Configurações → SQL*, com um exemplo que acompanha cada mudança.
- **Carregar CSV** (botão direito numa tabela da árvore): um `.csv` do projeto ou outro do computador;
  separador e codificação detectados (o CSV do Excel em português: `;`, vírgula decimal, Windows-1252),
  as primeiras linhas com a coluna da tabela de cada coluna do arquivo — ligadas pelo nome, que dá para
  trocar — e a opção de esvaziar a tabela antes. Números e datas (`22/10/2026`, `2026-10-22`) são
  convertidos pelo tipo da coluna; campo vazio vira NULL. É **tudo ou nada**: um erro desfaz a carga e
  diz a linha (e a coluna, quando o valor não serve). Sem autocommit, a carga fica pendente até o
  *Commit*. Mede-se em dezenas de milhares de linhas por segundo (SQL Server, uns 12 mil).
- **Botão direito no `.sql`**: *Executar a seleção* (ou *o comando*) e *Executar o arquivo*, além das
  ações de texto do editor.
- **Resultados**: uma aba por comando; a grade carrega mais linhas ao rolar e se usa como planilha —
  clique, arraste ou `Shift`+clique marcam um bloco; o nome da coluna, o número da linha ou `#` marcam
  a coluna, a linha ou tudo; setas e `Shift`+setas. `Ctrl+C` copia o bloco (cola em células do Excel),
  `Ctrl+Shift+C` com os nomes das colunas; clique duplo copia uma célula; o botão direito tem tudo isso.
  *CSV* (no rodapé ou no botão direito) roda a consulta de novo e grava **todas** as linhas num `.csv`
  na pasta do projeto — com `;` e vírgula decimal, como o Excel em português abre (muda em
  *Configurações → SQL*) — e oferece abrir. Um erro mostra a mensagem do banco e leva ao comando.
- **Transações**: sem *Commit automático* (o padrão), as alterações esperam **Commit** ou
  **Rollback** na barra; o ponto amarelo na conexão avisa. Com *Pedir confirmação* (o padrão), o
  que altera dados ou a estrutura pergunta antes, listando os comandos.
- **Claude Code**: usa as mesmas conexões, por ferramentas do editor (`bancos_conexoes`,
  `bancos_estrutura`, `bancos_consultar`, `bancos_plano`, `bancos_executar`). Consultar roda sem pedir
  licença, numa transação somente leitura; o plano de execução sai sem executar o comando; executar
  mostra o SQL no painel e espera o seu *sim* (e faz commit se tudo der certo). Ele trabalha numa
  conexão própria: a sua transação aberta no editor continua sua.
- **Skills para o Claude Code** (`plugins/bancos/claude`): Oracle, PostgreSQL, MySQL/MariaDB, SQL Server e SQLite (dialeto,
  dicionário de dados, planos), as regras de segurança (nada que altere sem você pedir, contar antes de
  um UPDATE/DELETE, DDL do Oracle faz commit, nada de sqlplus/psql por fora, dados pessoais só em
  agregados) e roteiros para analisar uma tabela, investigar uma consulta lenta e documentar um
  esquema. Vão só para as conversas que o editor abre (`--plugin-dir`): nada é escrito no projeto nem
  no seu `~/.claude`. Também dá para chamar direto: `/bancos:oracle`, `/bancos:analisar-tabela`…

## Claude Code

O assistente é o **seu** Claude Code: o editor não tem chave de API e nunca vê a sua senha. É uma
extensão (`plugins/claude-code`); as configurações dele ficam no
painel (a engrenagem), e *Configurações → Claude Code* leva até lá.

- **Onde ele roda**: numa pasta do Windows, o `claude` do Windows; numa pasta do WSL
  (`\\wsl.localhost\...`), o `claude` **de dentro da distro** (via `wsl.exe`, como o
  terminal) — instale e entre com a sua conta lá. Rodando o editor no próprio WSL/Linux
  (`--server-only`), o `claude` de lá. Quando o arquivo da máquina indica o servidor da empresa para
  os assistentes (veja o README do Fluxa Code), ele roda lá: o *Entrar* do painel entra no Claude Code
  do servidor, e o login fica lá.
- **Entrar**: sem ninguém conectado, o painel mostra *Entrar com o Claude* — a página da
  Anthropic abre numa aba, você autoriza e cola o código que ela mostra. É o mesmo login do
  terminal e do VS Code.
- **Licenças**: ler dentro do projeto roda sozinho (inclusive comandos que só leem: `ls`,
  `cat`, `grep`, `git status`…); editar e rodar comandos pede licença, com o diff ou o
  comando na frente, e avisa quando algo sai do projeto. *Sempre permitir* guarda o programa
  e o subcomando (`git status`) — nunca para `sed`, `rm`, `bash`, `python -c`…
- **Modos**: *pedir licença*, *editar sozinho* (comandos ainda pedem) e *plano* (só lê e
  planeja; o plano aparece com os botões para aprovar). `Shift+Tab` troca.
- **O que ele está fazendo**: a linha de baixo diz se está pensando (e com quantos tokens),
  qual ferramenta roda ou qual agente trabalha, e há quanto tempo. Um **agente** (subagente)
  aparece como um cartão só, com a descrição, o que ele está fazendo agora, os tokens e o tempo;
  aberto, mostra os passos dele (as ferramentas que usou) e o resumo que entregou — e um passo
  que precisa de licença pede ali dentro.
- **Conversas anteriores** (relógio no painel): as conversas desta pasta — as que o Claude Code
  gravou, inclusive as do terminal — reabrem com as mensagens à vista e continuam de onde pararam.
  A caixa no alto busca no que você escreveu em todas elas (sem ligar para acentos): um achado
  copia o prompt, ou abre a conversa nele.
- **Buscar e copiar**: a lupa (ou Ctrl+F no painel) busca na conversa — Enter sobe aos mais
  antigos; o botão de pessoa busca só nos seus prompts (vazio, passa por eles). Cada mensagem
  copia ao passar o mouse (as do Claude, em Markdown); as suas voltam para a caixa com
  *Usar de novo*. Com a caixa vazia, ↑ traz o que você já enviou.
- **Prompts** são comandos do Claude Code: arquivos `.claude/commands/*.md` do projeto
  (e os seus, em `~/.claude`), usados como `/nome` — aqui, no terminal e no VS Code.
- **Skills** (`.skill`, o zip que o Claude gera): um clique no arquivo na árvore — ou *Instalar
  skill* no painel, para um do computador — instala em `.claude/skills/` do projeto (vai junto
  com o repositório) ou nas suas, em todos os projetos: o `~/.claude` de onde o Claude Code roda
  (num projeto do WSL, o do distro). Vale nas conversas novas, como `/nome`.
- **Configurações** (engrenagem do painel): a conta, o modelo, o esforço, o modo inicial, a
  tecla de enviar, variáveis de ambiente e os comandos permitidos de vez.

Por dentro: o painel conversa com um `claude -p` em stream-json; um hook `PreToolUse` pergunta
ao editor antes de cada ferramenta por **arquivos** numa pasta temporária que os dois lados
enxergam (`/mnt/c/...` no WSL) — sem porta, então funciona do WSL sem rede espelhada.

## Codex

O outro assistente é o **seu** Codex (OpenAI), do mesmo jeito: o editor não tem chave de API e usa
a sua instalação, o seu login (`~/.codex`) e o seu plano. É uma extensão
(`plugins/codex`), ao lado do Claude Code no alto do painel; as configurações dele ficam em
*Configurações → Codex*.

- **Onde roda**: o `codex` do PATH — ou, sem ele, o que vem com a extensão do VS Code
  (`~/.vscode*/extensions/openai.chatgpt-*`), senão, no Windows, o do aplicativo do Codex
  (`%LOCALAPPDATA%\OpenAI\Codex\bin`). Numa pasta do WSL, o de **dentro do distro** (pelo
  `wsl.exe`, como o terminal).
- **Login**: sem ninguém conectado, *Entrar com o ChatGPT* abre a página no navegador e volta
  sozinho. É o mesmo login do terminal e do VS Code.
- **Permissões** são a proteção (sandbox) do próprio Codex, ajustada pelo modo a cada mensagem:
  *pedir licença* — a proteção só deixa ler, então ler roda sozinho e mudar arquivos, ou um comando
  que grava ou usa a rede, pede licença no painel com o diff ou o comando; *editar sozinho* — o modo
  "Agente" do Codex: ele grava dentro do projeto, e só sair dele pede licença; *planejar* — o modo
  de plano do próprio Codex: ele explora, pode fazer perguntas (respondidas no painel) e escreve um
  plano, que aparece com os botões para aprovar. Um comando pode ser liberado até o fim da conversa.
- **As ferramentas do editor** (Bancos, Bíblia) chegam a ele como ao Claude Code: a que só lê roda
  sozinha, as outras pedem licença.
- **Prompts e skills**, usados como `/nome`, listados numa conversa vazia como no painel do Claude
  Code: os prompts do projeto (`.codex/prompts/*.md`, e os comandos do Claude Code em
  `.claude/commands/` — expandidos pelo editor, `$ARGUMENTS` é o que você digita depois do nome) e
  as skills dele (`.agents/skills/`), os seus (`~/.codex`), as do
  próprio Codex e as das extensões — as skills do Bancos, a skill e os comandos da Bíblia. *Instalar
  skill* põe um `.skill` no projeto ou nas suas; *Novo prompt* escreve um em `.codex/prompts/`.
- **Conversas anteriores** (o relógio): as do Codex nesta pasta — também as do terminal e do VS
  Code — reabrem com as mensagens na tela e continuam. A busca e o copiar são os do painel, como no
  Claude Code (a caixa de escrever, a busca e a lista de conversas são de todos os assistentes).

Por dentro: o painel conversa com um `codex app-server` (JSON-RPC pela entrada e saída padrão, o
canal que a extensão do VS Code usa); cada conversa é uma das threads dele.

## LM Studio

Um modelo rodando no seu próprio computador, no [LM Studio](https://lmstudio.ai) (ou em qualquer
servidor que fale a API de chat da OpenAI), na coluna dos assistentes. É uma extensão
(`plugins/lm-studio`); as configurações dela ficam em *Configurações → LM Studio*.

- **Configurações**: o endereço do LM Studio (`http://localhost:1234/v1`, ou a variável
  `LMSTUDIO_URL`), o modelo (*Detectar modelos* lista o que o LM Studio tem) e o tamanho de contexto,
  que recarrega o modelo no LM Studio com essa janela.
- **Com uma pasta aberta**, o modelo lista pastas e lê arquivos sozinho. Gravar um arquivo e rodar um
  comando voltam como propostas, com o diff ou o comando, e só acontecem quando você aprova (uma a uma,
  ou todas de uma vez). Um arquivo gravado mantém a codificação (um em Windows-1252 continua assim), e
  um que mudou no disco depois da proposta não é sobrescrito.
- **Os comandos** rodam na pasta do projeto; um que passa do tempo é encerrado com tudo o que abriu,
  e no Windows a saída mantém os acentos.
- O arquivo aberto pode ir junto com uma mensagem (a caixa de marcar embaixo da caixa de texto).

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

## Publicando uma versão de uma extensão

1. A versão no `plugin.json` dela (e `fluxaCode`/`requires`, se agora precisar de mais novas), num commit.
2. `git tag -a bancos-v1.0.1 -m "Bancos 1.0.1"` e `git push origin bancos-v1.0.1` — a tag tem que bater
   com a versão daquela extensão, senão a rotina para.
3. *Actions → Release* monta o `.zip` dela (o da Bíblia com o banco, a partir das fontes abertas),
   confere que o Fluxa Code carrega a extensão e deixa um **rascunho** de release com ele e o SHA-256,
   publicado à mão.

## Licença

Apache License 2.0 (`LICENSE`, `NOTICE`); as obras de terceiros que elas levam:
`THIRD_PARTY_NOTICES.md`.
