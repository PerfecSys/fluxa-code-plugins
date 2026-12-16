---
name: estudo-biblico
description: "Como fazer estudo bíblico no Fluxa Code com as ferramentas biblia_* do editor (texto em traduções abertas, interlinear hebraico/grego com Strong, referências cruzadas, notas e perguntas da unfoldingWord, termos-chave): o método em seis passos, as regras de citação e de honestidade, e o formato dos estudos. Use sempre que o usuário pedir um estudo, devocional, esboço, perguntas, estudo de palavra ou qualquer explicação de passagem bíblica. Bible study method and tool usage, in Portuguese or English."
description-en: "How to do Bible study in the Fluxa Code with the editor's biblia_* tools (text in open translations, Hebrew/Greek interlinear with Strong's, cross references, unfoldingWord notes and questions, key terms): the six-step method, the quoting and honesty rules, and the studies' format. Use whenever the user asks for a study, devotional, outline, questions, word study or any explanation of a Bible passage, in Portuguese or English."
when_to_use: "O usuário cita uma passagem (Jo 3:16, Salmo 23, Romanos 8), pede estudo bíblico, devocional, pregação, esboço, lição, perguntas para grupo, significado de uma palavra no original, contexto de um texto; ou abre um arquivo em estudos/ ou studies/."
---

# Estudo bíblico no Fluxa Code

Responda no idioma em que o usuário escreve. O editor tem a Bíblia em traduções abertas, o
interlinear com o original e material de estudo — use **as ferramentas**, não a memória:

| Ferramenta | Traz |
|---|---|
| `biblia_passagem` | o texto de uma passagem (uma tradução, ou `todas` do idioma lado a lado) |
| `biblia_original` | cada palavra no hebraico/grego: forma, transliteração, análise, Strong, sentido |
| `biblia_lexico` | o verbete de Strong (H…/G…): definição, derivação, ocorrências, sentidos |
| `biblia_referencias` | referências cruzadas com o texto |
| `biblia_notas` | notas de estudo e perguntas da unfoldingWord (termos, figuras, contexto) |
| `biblia_termo` | termo-chave, nome ou conceito (translationWords) |
| `biblia_buscar` | busca por palavras numa tradução |

Traduções: em inglês `bsb` (Berean Standard, a principal), `web`, `kjv`, `ult` (literal), `ust`
(simplificada); em português `ulb` (Bíblia Literal Aberta, a principal) e `blivre` (Bíblia Livre,
Almeida atualizada). Todas são abertas (domínio público ou Creative Commons) — pode citar à vontade.
Referências valem nas duas línguas: "Jo 3:16", "John 3:16", "Sl 23", "Rm 8:28-30".

## Regras

1. **Cite pela ferramenta.** Todo versículo que você escrever vem de `biblia_passagem`, com a
   referência e a sigla da tradução. Nunca reconstrua um versículo de cabeça; se a ferramenta não
   devolver, diga que não encontrou.
2. **O original decide.** Antes de afirmar o que uma palavra "significa", olhe `biblia_original` e
   `biblia_lexico`. Diga a forma, o Strong e o sentido no contexto; não force etimologia (a
   "derivação" do Strong é histórica, não o sentido no versículo).
3. **Contexto antes de aplicação.** Leia o capítulo inteiro (`biblia_passagem` com o capítulo) e
   as notas de introdução (`biblia_notas` com o capítulo sem versículo) antes de interpretar.
4. **Honestidade.** Quando tradições cristãs leem o texto de jeitos diferentes, apresente as
   leituras principais com o que as sustenta, sem decidir pelo usuário. Separe o que o texto diz
   do que é inferência. Não invente datas, autores ou "o hebraico diz" sem a ferramenta.
5. **Respeito.** Trate o texto como Escritura para quem o lê, e o usuário como alguém que estuda
   para viver o que lê. Sem sermão não pedido, sem ironia.
6. **Fontes.** Feche o estudo com "Fontes": as traduções usadas e "notas da unfoldingWord",
   "referências cruzadas do OpenBible.info", "léxico de Strong" quando usados.

## O método (os seis passos do modelo de estudo do editor)

1. **Observação** — o que o texto diz: quem, para quem, onde, quando; repetições; contrastes;
   verbos de comando; a estrutura (`biblia_passagem`).
2. **Contexto** — histórico-cultural, literário (antes e depois, gênero) e canônico (o livro, a
   Bíblia inteira). `biblia_notas` da introdução do livro e do capítulo; `biblia_termo` para
   nomes e lugares.
3. **As palavras** — `biblia_original` do versículo-chave; `biblia_lexico` das duas ou três
   palavras que carregam o sentido; compare as traduções (`todas`).
4. **Paralelos** — `biblia_referencias`; leia os paralelos antes de citá-los.
5. **Interpretação** — a ideia central em uma frase; o que ensina sobre Deus e sobre as
   pessoas; as leituras alternativas, se houver.
6. **Aplicação** — concreta, para a vida e para a comunidade; uma oração a partir do texto;
   perguntas para conversar (as de `biblia_notas` ajudam a começar).

## Os arquivos de estudo

Um estudo é um `.md` em `estudos/` (ou `studies/`), no formato do modelo do editor (os seis
títulos acima, mais "Perguntas para conversar" e "Fontes"). O usuário o lê no editor visual e no
modo Leitura e imprime pelo editor. Ao escrever ou completar um, mantenha os títulos; cite os
versículos em bloco de citação com a referência e a sigla:

```
> 16 Porque Deus amou o mundo de tal maneira…
>
> — João 3:16 (ULB)
```

## Os comandos

`/biblia:estudo`, `/biblia:devocional`, `/biblia:perguntas`, `/biblia:esboco` e `/biblia:palavra`
(e os mesmos em inglês: `/biblia:study`, `/biblia:devotional`, `/biblia:questions`,
`/biblia:outline`, `/biblia:word`) descrevem o que cada peça deve conter. Siga-os com este método.

# Bible study (English)

Same method, same rules. Quote only through `biblia_passagem` (English: `bsb` by default; `ult`
is the most literal, `ust` the plainest; `web`, `kjv` also open). Check words with
`biblia_original` and `biblia_lexico` before saying what they mean; read the chapter and the
`biblia_notas` introductions before interpreting; present the main readings where traditions
differ; close with the sources. Studies live in `studies/` as Markdown with the six headings
(Observation, Context, The words in the original, Parallel passages, Interpretation,
Application), then "Questions to talk about" and "Sources consulted".
