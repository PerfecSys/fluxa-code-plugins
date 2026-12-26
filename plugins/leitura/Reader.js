// The reading column: the document's Markdown as a page set for reading ease — the font, the
// spaces between letters and words, the line height, short lines, a background without glare,
// a ruler that walks the lines by the keyboard, the syllables in two colours — and read aloud by the
// browser's voices with the word being said highlighted. Everything is a preference the reader
// keeps (localStorage, which the desktop app persists). Besides the system's voices, the neural ones
// (Kokoro, Piper) when their program is installed on the machine (backend.py, vozes/).

import { h, useState, useEffect, useRef, useCallback, useMemo, useI18n } from "/dist/fluxaway.js";
import { Select, Switch, Button } from "/dist/fluxaway-components.js";
import { markdownit, markdownitFootnote } from "/plugins/documentos/assets/prosemirror/prosemirror.js";
import { syllables } from "./syllables.js";
import { Speaker, NeuralSpeaker, neuralVoices, prepareNeural, voicesFor, voiceFor, voiceLanguages, speechAvailable } from "./speech.js";

const PREFS_KEY = "ce-leitura";

export const DEFAULTS = {
  font: "Atkinson Hyperlegible",
  size: 20, // px
  letterSpacing: 0.08, // em
  wordSpacing: 0.2, // em
  lineHeight: 1.8,
  width: "medium",
  theme: "cream",
  ruler: true,
  syllables: false,
  vowels: false,
  bold: true, // italics shown as bold
  rate: 1,
  speechLang: "", // the language read aloud (pt-BR, en-US…); "" = the editor's
  voice: "", // a voice's name, or "neural:<id>"; "" = the first of the language read aloud
};

// The languages offered for reading aloud, beside those of the voices the system has.
const SPEECH_LANGS = ["pt-BR", "pt-PT", "en-US", "en-GB", "es-ES", "fr-FR", "it-IT", "de-DE"];

function languageName(code, uiLang) {
  try {
    return new Intl.DisplayNames([uiLang, "pt-BR"], { type: "language" }).of(code) ?? code;
  } catch {
    return code;
  }
}

export const FONTS = [
  ["Atkinson Hyperlegible", "'Atkinson Hyperlegible', Verdana, sans-serif"],
  ["Lexend", "Lexend, Verdana, sans-serif"],
  ["OpenDyslexic", "OpenDyslexic, Verdana, sans-serif"],
  ["system", "Verdana, 'Segoe UI', Arial, sans-serif"],
];

// background and text: never pure white under pure black (the glare and the "swimming" text)
export const THEMES = {
  cream: { bg: "#faf3e0", fg: "#2b2a28", alt: "#1a5fb4", dim: "rgba(60, 50, 20, 0.11)" },
  yellow: { bg: "#fdf6c3", fg: "#2b2a1e", alt: "#1a5fb4", dim: "rgba(60, 50, 0, 0.11)" },
  blue: { bg: "#e4f0fb", fg: "#1f2a37", alt: "#9a3412", dim: "rgba(10, 30, 60, 0.11)" },
  green: { bg: "#e6f4e6", fg: "#1e2b1e", alt: "#1a5fb4", dim: "rgba(10, 40, 10, 0.11)" },
  gray: { bg: "#e9e9e7", fg: "#242424", alt: "#1a5fb4", dim: "rgba(0, 0, 0, 0.11)" },
  dark: { bg: "#1f2328", fg: "#e6e2d8", alt: "#8ab4f8", dim: "rgba(0, 0, 0, 0.38)" },
  white: { bg: "#ffffff", fg: "#222222", alt: "#1a5fb4", dim: "rgba(0, 0, 0, 0.1)" },
};
const WIDTHS = { narrow: "50ch", medium: "65ch", wide: "80ch", full: "none" };
const RATES = [0.7, 0.85, 1, 1.15, 1.3, 1.5];

export function loadPrefs() {
  try {
    const saved = JSON.parse(localStorage.getItem(PREFS_KEY) ?? "{}");
    return { ...DEFAULTS, ...(saved && typeof saved === "object" ? saved : {}) };
  } catch {
    return { ...DEFAULTS };
  }
}
function savePrefs(prefs) {
  try { localStorage.setItem(PREFS_KEY, JSON.stringify(prefs)); } catch { /* private window */ }
}

const md = markdownit({ html: false, linkify: false, typographer: true }).use(markdownitFootnote);

const WORD = /\p{L}[\p{L}\p{M}'’-]*/gu;
const VOWEL = /[aeiouáéíóúâêôãõàüAEIOUÁÉÍÓÚÂÊÔÃÕÀÜ]/;
const BLOCKS = "p, h1, h2, h3, h4, h5, h6, li, td, th, dd, dt, figcaption";
const enc = encodeURIComponent;
const NEURAL = "neural:";

function join(folder, rel) {
  const parts = (folder ? folder.split("/") : []).filter(Boolean);
  for (const p of rel.split("/")) {
    if (p === "..") parts.pop();
    else if (p && p !== ".") parts.push(p);
  }
  return parts.join("/");
}

// A word as spans: the syllables in two colours, the vowels marked.
function wordSpan(word, start, opts) {
  const span = document.createElement("span");
  span.className = "rd-w";
  span.dataset.o = String(start);
  const pieces = opts.syllables ? syllables(word) : [word];
  pieces.forEach((piece, i) => {
    const s = document.createElement("span");
    s.className = `rd-s rd-s${(i % 2) + 1}`;
    if (opts.vowels) {
      for (const ch of piece) {
        if (VOWEL.test(ch)) {
          const v = document.createElement("span");
          v.className = "rd-v";
          v.textContent = ch;
          s.append(v);
        } else {
          s.append(ch);
        }
      }
    } else {
      s.textContent = piece;
    }
    span.append(s);
  });
  return span;
}

// A link's address when it is somewhere on the web — null for the editor's own server, a file's name…
function webAddress(a) {
  return /^https?:$/.test(a.protocol) && a.origin !== location.origin ? a.href : null;
}

// In the system's browser: the desktop window has no address bar, nor a way back.
async function openOutside(url) {
  const res = await fetch("/api/config/open-url", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ url }),
  }).catch(() => null);
  if (!res?.ok) window.open(url, "_blank", "noopener");
}

// The Markdown as HTML in `root`, every word wrapped so it can be coloured and highlighted.
// Returns the blocks in reading order: { el, text, words: [{ start, el }] }.
export function renderDocument(root, text, { folder = "", syllables: syl = false, vowels = false } = {}) {
  root.innerHTML = md.render(text ?? "");
  for (const img of root.querySelectorAll("img")) {
    const src = img.getAttribute("src") ?? "";
    if (/^(https?:|data:|\/)/i.test(src)) continue;
    img.src = `/api/fs/raw?path=${enc(join(folder, src))}`;
  }
  for (const a of root.querySelectorAll("a")) {
    a.setAttribute("tabindex", "-1");
    // the document's own links (a note's) and an address of the web stay links; any other would take
    // the editor's window away from the editor
    if (!(a.getAttribute("href") ?? "").startsWith("#") && !webAddress(a)) a.removeAttribute("href");
  }
  const blocks = [];
  for (const el of root.querySelectorAll(BLOCKS)) {
    if (el.querySelector(BLOCKS)) continue; // a list item that holds paragraphs: those are the blocks
    const words = [];
    let offset = 0;
    const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    const nodes = [];
    for (let n = walker.nextNode(); n; n = walker.nextNode()) nodes.push(n);
    for (const node of nodes) {
      const value = node.nodeValue;
      if (node.parentElement?.closest("code, pre")) { offset += value.length; continue; }
      const frag = document.createDocumentFragment();
      let last = 0;
      for (const m of value.matchAll(WORD)) {
        if (m.index > last) frag.append(value.slice(last, m.index));
        const span = wordSpan(m[0], offset + m.index, { syllables: syl, vowels });
        words.push({ start: offset + m.index, el: span });
        frag.append(span);
        last = m.index + m[0].length;
      }
      if (last < value.length) frag.append(value.slice(last));
      offset += value.length;
      node.replaceWith(frag);
    }
    el.classList.add("rd-block");
    el.dataset.block = String(blocks.length);
    blocks.push({ el, text: el.textContent, words });
  }
  return blocks;
}

function Range({ label, value, min, max, step, format, onChange }) {
  return h("label", { className: "rd-range" },
    h("span", { className: "rd-range-label" }, label, h("b", null, format ? format(value) : value)),
    h("input", { type: "range", min, max, step, value, onInput: (e) => onChange(Number(e.target.value)) }));
}

export function Reader({ path, content, lang, onClose, toast }) {
  const { t } = useI18n();
  const [prefs, setPrefsState] = useState(loadPrefs);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [speech, setSpeech] = useState({ state: "idle", block: -1 }); // what the speaker is doing
  const speechLang = prefs.speechLang || lang; // the text's language, not necessarily the screens'
  const [voices, setVoices] = useState(() => (speechAvailable() ? voicesFor(speechLang) : []));
  const [neural, setNeural] = useState([]); // the neural voices installed: [{ id, nome, lang }]
  const neuralHere = neural.filter((v) => v.lang.slice(0, 2).toLowerCase() === speechLang.slice(0, 2).toLowerCase());
  const neuralChosen = (prefs.voice ?? "").startsWith(NEURAL) ? neuralHere.find((v) => NEURAL + v.id === prefs.voice) ?? null : null;
  const [ruler, setRuler] = useState(null); // the band: { top, height } in the page's coordinates
  const linesRef = useRef(null); // the page's lines [{ top, height }], computed when needed
  const scrollRef = useRef(null);
  const pageRef = useRef(null);
  const blocksRef = useRef([]);
  const speakerRef = useRef(null);
  const neuralRef = useRef(null);
  const activeRef = useRef(null); // the one reading: speakerRef's or neuralRef's
  const currentWordRef = useRef(null);
  const prefsRef = useRef(prefs);
  prefsRef.current = prefs;
  const folder = path.split("/").slice(0, -1).join("/");

  const setPrefs = useCallback((changes) => {
    setPrefsState((cur) => {
      const next = { ...cur, ...changes };
      savePrefs(next);
      return next;
    });
  }, []);

  // the voices arrive late in Chrome; the language's first when it changes
  useEffect(() => {
    if (!speechAvailable()) return;
    const refresh = () => setVoices(voicesFor(speechLang));
    refresh();
    window.speechSynthesis.addEventListener("voiceschanged", refresh);
    return () => window.speechSynthesis.removeEventListener("voiceschanged", refresh);
  }, [speechLang]);

  // the neural voices, once; the one chosen is loaded before ▶ (Kokoro's first load takes seconds)
  useEffect(() => {
    let alive = true;
    neuralVoices().then((list) => { if (alive) setNeural(list); });
    return () => { alive = false; };
  }, []);
  useEffect(() => {
    if (neuralChosen) prepareNeural(neuralChosen.id);
  }, [neuralChosen?.id]);


  const markWord = useCallback((blockIndex, charIndex) => {
    const block = blocksRef.current[blockIndex];
    if (!block) return;
    let word = null;
    for (const w of block.words) {
      if (w.start <= charIndex) word = w; else break;
    }
    currentWordRef.current?.classList.remove("rd-current");
    if (!word) return;
    word.el.classList.add("rd-current");
    currentWordRef.current = word.el;
    const page = pageRef.current;
    const scroll = scrollRef.current;
    if (page && scroll) {
      // the ruler on the word's line; the page scrolls when the word leaves the view
      const box = word.el.getBoundingClientRect();
      setRuler({ top: box.top - page.getBoundingClientRect().top + page.offsetTop, height: box.height });
      const view = scroll.getBoundingClientRect();
      if (box.top < view.top + 40 || box.bottom > view.bottom - 40) word.el.scrollIntoView({ block: "center", behavior: "smooth" });
    }
  }, []);

  // the speakers, once: the system's voices' and the neural ones', with the same callbacks
  useEffect(() => {
    const callbacks = {
      onWord: markWord,
      onBlock: (i) => {
        for (const b of blocksRef.current) b.el.classList.toggle("rd-reading", b === blocksRef.current[i]);
        setSpeech({ state: "speaking", block: i });
      },
      onEnd: () => {
        currentWordRef.current?.classList.remove("rd-current");
        for (const b of blocksRef.current) b.el.classList.remove("rd-reading");
        setSpeech({ state: "idle", block: -1 });
      },
      onError: (error) => {
        currentWordRef.current?.classList.remove("rd-current");
        for (const b of blocksRef.current) b.el.classList.remove("rd-reading");
        setSpeech({ state: "idle", block: -1 });
        toast?.error?.(t("rd.speechFailed", { error }));
      },
    };
    const speaker = speechAvailable() ? new Speaker({ lang, ...callbacks }) : null;
    const neuralSpeaker = new NeuralSpeaker(callbacks);
    speakerRef.current = speaker;
    neuralRef.current = neuralSpeaker;
    return () => { speaker?.stop(); neuralSpeaker.stop(); };
  }, [lang]);

  // the document as a page; again when the text or the word options change (not mid-reading)
  useEffect(() => {
    if (!pageRef.current) return;
    if (activeRef.current?.state === "speaking" || activeRef.current?.state === "paused") return;
    const id = setTimeout(() => {
      if (!pageRef.current) return;
      blocksRef.current = renderDocument(pageRef.current, content, { folder, syllables: prefs.syllables, vowels: prefs.vowels });
    }, 200);
    return () => clearTimeout(id);
  }, [content, folder, prefs.syllables, prefs.vowels]);

  const startAt = (index) => {
    activeRef.current?.stop();
    if (neuralChosen && neuralRef.current) {
      const speaker = neuralRef.current;
      speaker.rate = prefs.rate;
      speaker.voice = neuralChosen.id;
      activeRef.current = speaker;
      setSpeech({ state: "speaking", block: index });
      speaker.start(blocksRef.current, index);
      return;
    }
    const speaker = speakerRef.current;
    activeRef.current = speaker;
    if (!speaker) { toast?.error?.(t("rd.noSpeech")); return; }
    if (!voices.length) { toast?.error?.(t("rd.noVoices")); return; }
    speaker.rate = prefs.rate;
    speaker.lang = speechLang;
    speaker.voice = voices.find((v) => v.name === prefs.voice) ?? voiceFor(voices, speechLang);
    if (!speaker.voice) toast?.warning?.(t("rd.noVoiceForLang", { language: languageName(speechLang, lang) }), { duration: 8000 });
    speaker.start(blocksRef.current, index);
  };
  const play = () => {
    const speaker = activeRef.current;
    if (speaker?.state === "paused") { speaker.resume(); setSpeech((s) => ({ ...s, state: "speaking" })); return; }
    startAt(0);
  };
  const pause = () => { activeRef.current?.pause(); setSpeech((s) => ({ ...s, state: "paused" })); };
  const stop = () => {
    activeRef.current?.stop();
    currentWordRef.current?.classList.remove("rd-current");
    for (const b of blocksRef.current) b.el.classList.remove("rd-reading");
    setSpeech({ state: "idle", block: -1 });
  };

  // The ruler sits on a line of the text and walks by the keyboard: ↓ ↑ (or Space, Shift+Space)
  // one line, PageDown/PageUp ten, Home/End the first and the last; a click puts it on the
  // line clicked. It stays where it was put — a reader shouldn't have to hold the mouse still.
  const pageLines = () => {
    if (linesRef.current) return linesRef.current;
    const page = pageRef.current;
    if (!page) return [];
    const pageTop = page.getBoundingClientRect().top - page.offsetTop;
    const lines = [];
    for (const block of blocksRef.current) {
      const range = document.createRange();
      range.selectNodeContents(block.el);
      for (const r of range.getClientRects()) {
        if (r.height < 4 || r.width < 1) continue;
        const top = Math.round(r.top - pageTop);
        const last = lines[lines.length - 1];
        if (last && Math.abs(last.top - top) < 3) last.height = Math.max(last.height, r.height);
        else lines.push({ top, height: r.height });
      }
    }
    lines.sort((a, b) => a.top - b.top);
    linesRef.current = lines;
    return lines;
  };
  const rulerTo = (index) => {
    const lines = pageLines();
    if (!lines.length) return;
    const i = Math.max(0, Math.min(index, lines.length - 1));
    const line = lines[i];
    setRuler({ top: line.top, height: line.height, index: i });
    const scroll = scrollRef.current;
    if (scroll) {
      const y = line.top - scroll.clientHeight / 2 + line.height / 2;
      if (line.top < scroll.scrollTop + 40 || line.top + line.height > scroll.scrollTop + scroll.clientHeight - 40) scroll.scrollTo({ top: y, behavior: "smooth" });
    }
  };
  const rulerIndex = () => {
    if (ruler?.index != null) return ruler.index;
    if (!ruler) return -1;
    const lines = pageLines();
    let best = 0;
    for (let i = 0; i < lines.length; i++) if (Math.abs(lines[i].top - ruler.top) < Math.abs(lines[best].top - ruler.top)) best = i;
    return best;
  };
  const onKeyDown = (e) => {
    if (!prefs.ruler || speech.state === "speaking") return;
    const step = { ArrowDown: 1, ArrowUp: -1, PageDown: 10, PageUp: -10, " ": e.shiftKey ? -1 : 1, Enter: 1 }[e.key];
    if (step === undefined && e.key !== "Home" && e.key !== "End") return;
    e.preventDefault();
    if (e.key === "Home") rulerTo(0);
    else if (e.key === "End") rulerTo(Infinity);
    else rulerTo(rulerIndex() + step);
  };
  const onClick = (e) => {
    const link = e.target.closest?.(".rd-page a[href]");
    const address = link && webAddress(link);
    if (address) {
      e.preventDefault();
      openOutside(address);
      return;
    }
    if (!prefs.ruler || speech.state === "speaking") return;
    const page = pageRef.current;
    if (!page || !page.contains(e.target)) return;
    const y = e.clientY - page.getBoundingClientRect().top + page.offsetTop;
    const lines = pageLines();
    let best = -1;
    for (let i = 0; i < lines.length; i++) if (y >= lines[i].top - 2 && y <= lines[i].top + lines[i].height + 2) { best = i; break; }
    if (best >= 0) rulerTo(best);
    scrollRef.current?.focus({ preventScroll: true });
  };
  // the column takes the keyboard when it opens, so ↓ ↑ walk the lines at once
  useEffect(() => {
    const id = setTimeout(() => scrollRef.current?.focus({ preventScroll: true }), 350);
    return () => clearTimeout(id);
  }, []);

  // the lines move when the text, the look or the width change: measure again, and keep the
  // ruler on the line it was at (the first one when the page is new)
  useEffect(() => {
    linesRef.current = null;
    if (!prefs.ruler) { setRuler(null); return; }
    const id = setTimeout(() => {
      linesRef.current = null;
      const lines = pageLines();
      if (!lines.length) return;
      setRuler((cur) => {
        const i = Math.max(0, Math.min(cur?.index ?? 0, lines.length - 1));
        return { top: lines[i].top, height: lines[i].height, index: i };
      });
    }, 320); // after the render effect (200 ms) and the fonts
    const onResize = () => { linesRef.current = null; };
    window.addEventListener("resize", onResize);
    return () => { clearTimeout(id); window.removeEventListener("resize", onResize); };
  }, [content, prefs.ruler, prefs.font, prefs.size, prefs.lineHeight, prefs.letterSpacing, prefs.wordSpacing, prefs.width, prefs.syllables, prefs.vowels, prefs.bold]);
  const onDoubleClick = (e) => {
    const block = e.target.closest?.(".rd-block");
    if (block?.dataset.block) startAt(Number(block.dataset.block));
  };

  const theme = THEMES[prefs.theme] ?? THEMES.cream;
  const fontStack = FONTS.find(([name]) => name === prefs.font)?.[1] ?? FONTS[0][1];
  const style = {
    "--rd-font": fontStack,
    "--rd-size": `${prefs.size}px`,
    "--rd-ls": `${prefs.letterSpacing}em`,
    "--rd-ws": `${prefs.wordSpacing}em`,
    "--rd-lh": String(prefs.lineHeight),
    "--rd-width": WIDTHS[prefs.width] ?? WIDTHS.medium,
    "--rd-bg": theme.bg,
    "--rd-fg": theme.fg,
    "--rd-alt": theme.alt,
    "--rd-dim": theme.dim,
  };
  const speaking = speech.state === "speaking";
  const voiceOptions = useMemo(() => [
    { value: "", label: t("rd.voiceAuto") },
    ...neuralHere.map((v) => ({ value: NEURAL + v.id, label: t("rd.neuralVoice", { name: v.nome, lang: v.lang }) })),
    ...voices.map((v) => ({ value: v.name, label: `${v.name} (${v.lang})` })),
  ], [voices, neural, speechLang, t]);
  const langOptions = useMemo(() => {
    const codes = [...new Set([...SPEECH_LANGS, ...voiceLanguages(voices)])];
    return [
      { value: "", label: t("rd.speechLangAuto", { language: languageName(lang, lang) }) },
      ...codes.map((code) => ({ value: code, label: languageName(code, lang) })),
    ];
  }, [voices, lang, t]);
  const noVoiceForLang = voices.length > 0 && !voiceFor(voices, speechLang) && !neuralHere.length;
  const canSpeak = speechAvailable() || neural.length > 0;

  return h("div", { className: `rd${prefs.bold ? " rd-bold" : ""}`, style },
    h("div", { className: "rd-bar" },
      h("i", { className: "bi bi-universal-access" }),
      h("span", { className: "rd-title" }, t("rd.title")),
      h("div", { className: "rd-tools" },
        h("button", { type: "button", className: "rd-tool", title: speaking ? t("rd.pause") : speech.state === "paused" ? t("rd.resume") : t("rd.read"), onClick: speaking ? pause : play },
          h("i", { className: `bi ${speaking ? "bi-pause-fill" : "bi-play-fill"}` })),
        speech.state !== "idle" && h("button", { type: "button", className: "rd-tool", title: t("rd.stop"), onClick: stop },
          h("i", { className: "bi bi-stop-fill" })),
        h("button", { type: "button", className: `rd-tool${settingsOpen ? " is-active" : ""}`, title: t("rd.settingsTitle"), ariaExpanded: settingsOpen ? "true" : "false", onClick: () => setSettingsOpen(!settingsOpen) },
          h("i", { className: "bi bi-sliders" })),
        h("button", { type: "button", className: "rd-tool", title: t("rd.close"), onClick: onClose },
          h("i", { className: "bi bi-x-lg" })),
      ),
    ),
    settingsOpen && h("div", { className: "rd-settings" },
      h("div", { className: "rd-settings-grid" },
        h(Select, {
          label: t("rd.font"), value: prefs.font,
          options: FONTS.map(([name]) => ({ value: name, label: name === "system" ? t("rd.font.system") : name })),
          onChange: (e) => setPrefs({ font: e.target.value }),
        }),
        h(Select, {
          label: t("rd.width"), value: prefs.width,
          options: Object.keys(WIDTHS).map((k) => ({ value: k, label: t(`rd.width.${k}`) })),
          onChange: (e) => setPrefs({ width: e.target.value }),
        }),
        h(Range, { label: t("rd.size"), value: prefs.size, min: 14, max: 36, step: 1, format: (v) => `${v} px`, onChange: (size) => setPrefs({ size }) }),
        h(Range, { label: t("rd.lineHeight"), value: prefs.lineHeight, min: 1.2, max: 2.6, step: 0.1, format: (v) => v.toFixed(1), onChange: (lineHeight) => setPrefs({ lineHeight }) }),
        h(Range, { label: t("rd.letterSpacing"), value: prefs.letterSpacing, min: 0, max: 0.3, step: 0.02, format: (v) => `${Math.round(v * 100)}%`, onChange: (letterSpacing) => setPrefs({ letterSpacing }) }),
        h(Range, { label: t("rd.wordSpacing"), value: prefs.wordSpacing, min: 0, max: 0.8, step: 0.05, format: (v) => `${Math.round(v * 100)}%`, onChange: (wordSpacing) => setPrefs({ wordSpacing }) }),
      ),
      h("div", { className: "rd-themes", role: "radiogroup", ariaLabel: t("rd.theme") },
        h("span", { className: "rd-range-label" }, t("rd.theme")),
        Object.entries(THEMES).map(([key, th]) => h("button", {
          key, type: "button", role: "radio", ariaChecked: prefs.theme === key ? "true" : "false",
          className: `rd-theme${prefs.theme === key ? " is-active" : ""}`, title: t(`rd.theme.${key}`),
          style: { background: th.bg, color: th.fg }, onClick: () => setPrefs({ theme: key }),
        }, "Aa")),
      ),
      h("div", { className: "rd-switches" },
        h(Switch, { label: t("rd.ruler"), checked: prefs.ruler, onChange: (e) => setPrefs({ ruler: e.target.checked }) }),
        h(Switch, { label: t("rd.syllables"), checked: prefs.syllables, onChange: (e) => setPrefs({ syllables: e.target.checked }) }),
        h(Switch, { label: t("rd.vowels"), checked: prefs.vowels, onChange: (e) => setPrefs({ vowels: e.target.checked }) }),
        h(Switch, { label: t("rd.bold"), checked: prefs.bold, onChange: (e) => setPrefs({ bold: e.target.checked }) }),
      ),
      canSpeak && h("div", { className: "rd-settings-grid" },
        h(Select, {
          label: t("rd.speechLang"), value: prefs.speechLang, options: langOptions,
          // another language: its own voice, not the one picked for the language before
          onChange: (e) => setPrefs({ speechLang: e.target.value, voice: "" }),
        }),
        h(Select, {
          label: t("rd.rate"), value: String(prefs.rate),
          options: RATES.map((r) => ({ value: String(r), label: `${r}×` })),
          onChange: (e) => setPrefs({ rate: Number(e.target.value) }),
        }),
        h("div", { className: "rd-wide" },
          h(Select, { label: t("rd.voice"), value: prefs.voice, options: voiceOptions, onChange: (e) => setPrefs({ voice: e.target.value }) })),
        noVoiceForLang && h("p", { className: "rd-hint rd-wide rd-warning" },
          t("rd.noVoiceForLang", { language: languageName(speechLang, lang) })),
      ),
      h("div", { className: "rd-settings-foot" },
        h("span", { className: "rd-hint" }, t("rd.hint"), " ", canSpeak ? t("rd.readFromHere") : ""),
        h(Button, { variant: "text", onClick: () => { savePrefs(DEFAULTS); setPrefsState({ ...DEFAULTS }); } }, t("rd.reset")),
      ),
    ),
    h("div", {
      ref: scrollRef, className: "rd-scroll", tabIndex: 0,
      onKeyDown, onClick, onDblClick: onDoubleClick,
    },
      prefs.ruler && ruler !== null && h("div", { className: "rd-ruler", style: { top: `${ruler.top}px`, height: `${ruler.height}px` } }),
      h("article", { ref: pageRef, className: "rd-page", lang }),
    ),
  );
}
