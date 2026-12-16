// The document on paper as it looks in the visual editor — on light paper, whatever the
// screen's, and without what only the screen shows: the spelling squiggles, the search
// hits, the "page break" label (a page break is a real one on paper).

const LINKS = [
  "/plugins/documentos/assets/prosemirror/prosemirror.css",
  "/plugins/documentos/assets/fonts/book-fonts.css",
  "/plugins/documentos/DocEditor.css",
];

const CSS = `
@page { size: A4; margin: 22mm 20mm; }
* { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
html, body { margin: 0; background: #fff; }
.bk-editor { display: block; }
.bk-paper { max-width: none; margin: 0; box-shadow: none; background: #fff; }
.bk-doc { min-height: 0; padding: 0; font-size: 12pt; }
.bk-doc .bk-page-break { break-after: page; height: 0; margin: 0; border: 0; }
.bk-doc .bk-page-break::after { display: none; }
.bk-doc h1, .bk-doc h2, .bk-doc h3 { break-after: avoid; }
.bk-doc p { orphans: 2; widows: 2; }
.bk-doc img, .bk-doc .bk-image { break-inside: avoid; max-width: 100%; }
.bk-doc tr { break-inside: avoid; }
.bk-doc .tableWrapper { overflow: visible; }
`;

const SCREEN_ONLY = ["bk-misspelled", "bk-find-match", "bk-find-current"];

// The open document (the visual editor on screen) → the print dialog.
export function printDocument(app, path) {
  const live = document.querySelector(".bk-editor .bk-doc");
  if (!live) throw new Error(app.t("doc.printNothing"));
  const font = getComputedStyle(live.closest(".bk-paper") ?? live).getPropertyValue("--bk-font").trim();
  const copy = live.cloneNode(true);
  copy.removeAttribute("contenteditable");
  copy.querySelectorAll(".ProseMirror-gapcursor, .ProseMirror-dropcursor").forEach((el) => el.remove());
  copy.querySelectorAll(SCREEN_ONLY.map((c) => `.${c}`).join(", ")).forEach((el) => el.classList.remove(...SCREEN_ONLY));
  const body = `<div class="bk-editor"><div class="bk-paper" style="--bk-zoom: 1; ${font ? `--bk-font: ${font};` : ""}">`
    + `${copy.outerHTML}</div></div>`;
  return app.print.page({ title: path, body, css: CSS, links: LINKS, lang: copy.getAttribute("lang") || undefined });
}
