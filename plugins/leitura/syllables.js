// Syllables of a Portuguese word, by the rules of the grammar — for colouring them in the
// reading mode (two colours alternating helps decoding long words). It is a reader's aid, not a
// hyphenator: a word divided differently from the dictionary only shows a different colour.
//
//   syllables("paralelepípedo") → ["pa", "ra", "le", "le", "pí", "pe", "do"]
//
// The rules: a consonant between vowels starts the next syllable (ca-sa); the clusters with l/r
// (br, cl, pr…) and the digraphs ch, lh, nh, qu, gu stay together and start a syllable; rr, ss,
// sc, sç, xc and the other pairs split (car-ro, pas-sa, nas-cer, por-ta); a falling diphthong
// (ai, eu, ou, ão…) stays in one syllable; two strong vowels, or an accented i/u beside a vowel,
// are a hiatus (co-e-lho, sa-í-da, ra-i-nha); an i/u after a consonant before an unaccented
// vowel is a rising diphthong (quan-do, á-gua, his-tó-ria).

const VOWELS = "aeiouáéíóúâêôãõàü";
const STRONG = "aeoáéóâêôãõà";
const ACCENTED = "áéíóúâêôãõà";
const CLUSTERS = new Set(["br", "cr", "dr", "fr", "gr", "pr", "tr", "vr", "bl", "cl", "fl", "gl", "pl", "tl"]);
const DIGRAPHS = new Set(["ch", "lh", "nh", "qu", "gu"]);

const isWeak = (c) => c === "i" || c === "u";
const isStrong = (c) => STRONG.includes(c);

// Which letters sound as vowels: the u of que/qui/gue/gui is silent.
function vowelMap(w) {
  const vowel = new Array(w.length).fill(false);
  for (let i = 0; i < w.length; i++) {
    const c = w[i];
    if (!VOWELS.includes(c)) continue;
    if (c === "u" && i > 0 && "qg".includes(w[i - 1]) && i + 1 < w.length && "eiéíê".includes(w[i + 1])) continue;
    vowel[i] = true;
  }
  return vowel;
}

// The vowel nuclei as [start, end] (inclusive): a vowel alone or a diphthong.
function nucleiOf(w, vowel) {
  const out = [];
  let i = 0;
  while (i < w.length) {
    if (!vowel[i]) { i++; continue; }
    let end = i;
    const a = w[i];
    const b = i + 1 < w.length && vowel[i + 1] ? w[i + 1] : "";
    if (b) {
      const nasal = "ãõ".includes(a) && "oe".includes(b); // ão, ãe, õe
      const falling = isWeak(b) && !(isWeak(a) && a === b) && !ACCENTED.includes(a) || nasal
        || (isStrong(a) && !ACCENTED.includes(a) && isWeak(b)); // ai, eu, ou, iu, ui — but not sa-í-da
      const afterQG = a === "u" && i > 0 && "qg".includes(w[i - 1]);
      const rising = isWeak(a) && (afterQG || (isStrong(b) && !ACCENTED.includes(b) && (i === 0 || !vowel[i - 1])));
      if (falling && w.slice(i + 2, i + 4) === "nh") end = i; // ra-i-nha, mo-i-nho
      else if (falling || rising) end = i + 1;
    }
    out.push([i, end]);
    i = end + 1;
  }
  return out;
}

export function syllables(word) {
  const w = word.toLowerCase();
  if (w.length <= 2) return [word];
  const vowel = vowelMap(w);
  const nuclei = nucleiOf(w, vowel);
  if (nuclei.length <= 1) return [word];

  const out = [];
  let prev = 0;
  for (let k = 1; k < nuclei.length; k++) {
    const from = nuclei[k - 1][1] + 1; // first consonant after the previous nucleus
    const to = nuclei[k][0]; // this nucleus
    const cons = w.slice(from, to);
    let start;
    if (cons.length === 0) start = to; // hiatus: co-e-lho
    else if (cons.length === 1) start = from; // ca-sa
    else {
      const last2 = cons.slice(-2);
      start = CLUSTERS.has(last2) || DIGRAPHS.has(last2) ? to - 2 : to - 1; // a-bra-ço, fi-lho | por-ta, car-ro
    }
    if (start > prev) {
      out.push(word.slice(prev, start));
      prev = start;
    }
  }
  out.push(word.slice(prev));
  return out.filter(Boolean);
}
