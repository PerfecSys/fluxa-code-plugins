// The fonts the editor carries: assets/fonts/book-fonts.css has an @font-face for each,
// so a book's PDF embeds them on any computer. Any other name is a font installed on
// this one (GET /api/plugins/documentos/fonts lists both; backend.py keeps the same list).

export const BUNDLED_FONTS = [
  "Literata",
  "EB Garamond",
  "Caveat",
  "Patrick Hand",
  "Gochi Hand",
  "Gloria Hallelujah",
  "Reenie Beanie",
  "Indie Flower",
  "Shadows Into Light",
  "Kalam",
  "Courier Prime",
  "Special Elite",
];
