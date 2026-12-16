// Reading aloud with the browser's own voices (speechSynthesis: Windows' voices in the exe,
// the system's on Linux). One utterance per block, so a long document never hits Chrome's
// cut-off of long utterances, and the word being said is reported by its offset in the block.

const norm = (lang) => (lang ?? "").replace("_", "-").toLowerCase();

// Every voice, the language's first: the exact one (pt-BR), then the same language elsewhere (pt-PT).
export function voicesFor(lang) {
  const all = window.speechSynthesis?.getVoices?.() ?? [];
  const want = norm(lang || "pt-BR");
  const prefix = want.slice(0, 2);
  const exact = all.filter((v) => norm(v.lang) === want);
  const same = all.filter((v) => !exact.includes(v) && norm(v.lang).startsWith(prefix));
  const others = all.filter((v) => !exact.includes(v) && !same.includes(v));
  return [...exact, ...same, ...others];
}

// The voice that speaks a language, or null when the system has none: left to the browser, a
// Portuguese text would be read by its default voice — an English one, with its accent.
export function voiceFor(voices, lang) {
  const want = norm(lang);
  return voices.find((v) => norm(v.lang) === want)
    ?? voices.find((v) => norm(v.lang).slice(0, 2) === want.slice(0, 2))
    ?? null;
}

// The languages the system can read aloud (pt-BR, en-GB…), each once.
export function voiceLanguages(voices) {
  return [...new Set(voices.map((v) => v.lang.replace("_", "-")))];
}

export const speechAvailable = () => typeof window !== "undefined" && "speechSynthesis" in window && "SpeechSynthesisUtterance" in window;

export class Speaker {
  constructor({ lang = "pt-BR", onWord, onBlock, onEnd, onError } = {}) {
    this.lang = lang;
    this.rate = 1;
    this.voice = null; // a SpeechSynthesisVoice, or null for the browser's choice
    this.onWord = onWord;
    this.onBlock = onBlock;
    this.onEnd = onEnd;
    this.onError = onError;
    this.blocks = [];
    this.index = -1;
    this.state = "idle"; // idle | speaking | paused
    this.utterance = null;
  }

  // blocks: [{ text }] in reading order; from: the block to start at.
  start(blocks, from = 0) {
    this.stop();
    this.blocks = blocks;
    this.index = from - 1;
    this.state = "speaking";
    this.next();
  }

  next() {
    if (this.state !== "speaking") return;
    this.index += 1;
    while (this.index < this.blocks.length && !this.blocks[this.index].text.trim()) this.index += 1;
    if (this.index >= this.blocks.length) {
      this.state = "idle";
      this.onEnd?.();
      return;
    }
    const block = this.blocks[this.index];
    const u = new SpeechSynthesisUtterance(block.text);
    u.lang = this.voice?.lang ?? this.lang;
    u.rate = this.rate;
    if (this.voice) u.voice = this.voice;
    u.onboundary = (e) => {
      if (e.name === "word" || e.charLength) this.onWord?.(this.index, e.charIndex);
    };
    u.onend = () => { if (this.utterance === u) this.next(); };
    u.onerror = (e) => {
      if (this.utterance !== u) return; // cancelled by stop()
      if (e.error === "interrupted" || e.error === "canceled") return;
      this.state = "idle";
      this.onError?.(e.error);
    };
    this.utterance = u;
    this.onBlock?.(this.index);
    window.speechSynthesis.speak(u);
  }

  pause() {
    if (this.state !== "speaking") return;
    this.state = "paused";
    window.speechSynthesis.pause();
  }

  resume() {
    if (this.state !== "paused") return;
    this.state = "speaking";
    window.speechSynthesis.resume();
  }

  stop() {
    this.state = "idle";
    this.utterance = null;
    try { window.speechSynthesis.cancel(); } catch { /* no synthesis */ }
  }
}

// The neural voices — Kokoro and Piper, in a program of their own beside the editor (backend.py →
// vozes/vozes.py), where they were installed (vozes/instalar.ps1). Their ids ("kokoro:pm_alex")
// come from there; none when that program isn't installed.
const API = "/api/plugins/leitura";

export async function neuralVoices() {
  try {
    const res = await fetch(`${API}/vozes`);
    return res.ok ? (await res.json()).vozes ?? [] : [];
  } catch {
    return [];
  }
}

// The model loaded before the first ▶: Kokoro's first load takes seconds.
export function prepareNeural(id) {
  fetch(`${API}/preparar`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ voz: id }) })
    .catch(() => {});
}

// A block in sentences, each with where it starts in the block: a neural voice says one at a time,
// and the next is made while this one plays.
export function sentences(text) {
  const out = [];
  let start = 0;
  const cut = (end) => {
    const piece = text.slice(start, end);
    const body = piece.trim();
    if (/[\p{L}\p{N}]/u.test(body)) out.push({ offset: start + piece.length - piece.trimStart().length, text: body });
    start = end;
  };
  const end = /[.!?…]+["'»”’)\]]*\s+/g;
  for (let m = end.exec(text); m; m = end.exec(text)) cut(m.index + m[0].length);
  cut(text.length);
  return out;
}

// Reading aloud with a neural voice: the same as Speaker for the reader (start, pause, resume, stop,
// onWord/onBlock/onEnd/onError). Each sentence's audio comes from backend.py with when each of its
// words begins, and the word being said is followed by the audio's own clock.
export class NeuralSpeaker {
  constructor({ onWord, onBlock, onEnd, onError } = {}) {
    this.onWord = onWord;
    this.onBlock = onBlock;
    this.onEnd = onEnd;
    this.onError = onError;
    this.rate = 1;
    this.voice = null; // a neural voice's id
    this.state = "idle"; // idle | speaking | paused
    this.pieces = []; // [{ block, offset, text }] from the block it started at
    this.pos = 0;
    this.run = 0; // a stop() or a new start() leaves what the one before was doing
    this.made = new Map(); // piece → Promise<{ url, words }>
    this.audio = null;
    this.follow = null;
    this.frame = 0;
  }

  start(blocks, from = 0) {
    this.stop();
    this.pieces = [];
    blocks.forEach((b, i) => {
      if (i >= from) for (const s of sentences(b.text ?? "")) this.pieces.push({ block: i, ...s });
    });
    this.state = "speaking";
    this.pos = 0;
    this.block = -1;
    this.play(++this.run);
  }

  make(i) {
    if (i >= this.pieces.length) return null;
    if (!this.made.has(i)) {
      const made = fetch(`${API}/falar`, {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ voz: this.voice, texto: this.pieces[i].text }),
      }).then(async (res) => {
        if (!res.ok) {
          const data = await res.json().catch(() => ({}));
          throw new Error(typeof data.detail === "string" ? data.detail : `HTTP ${res.status}`);
        }
        const words = JSON.parse(res.headers.get("X-Palavras") || "[]");
        return { url: URL.createObjectURL(await res.blob()), words };
      });
      made.catch(() => {});
      this.made.set(i, made);
    }
    return this.made.get(i);
  }

  async play(run) {
    if (run !== this.run || this.state === "idle") return;
    if (this.pos >= this.pieces.length) {
      this.clear();
      this.onEnd?.();
      return;
    }
    const piece = this.pieces[this.pos];
    if (piece.block !== this.block) {
      this.block = piece.block;
      this.onBlock?.(piece.block);
    }
    let made;
    try {
      made = await this.make(this.pos);
    } catch (err) {
      if (run === this.run) this.fail(err.message);
      return;
    }
    if (run !== this.run) return;
    this.make(this.pos + 1); // the next one, while this one plays
    const audio = new Audio(made.url);
    audio.playbackRate = this.rate;
    audio.preservesPitch = true;
    let said = -1;
    const follow = () => {
      const now = audio.currentTime + 0.03;
      let k = said;
      while (k + 1 < made.words.length && made.words[k + 1][1] <= now) k += 1;
      if (k !== said && k >= 0) {
        said = k;
        this.onWord?.(piece.block, piece.offset + made.words[k][0]);
      }
    };
    audio.onended = () => {
      if (run !== this.run || this.audio !== audio) return;
      cancelAnimationFrame(this.frame);
      this.follow = null;
      URL.revokeObjectURL(made.url);
      this.made.delete(this.pos);
      this.audio = null; // a pause before the next one is made has nothing to resume
      this.pos += 1;
      this.play(run);
    };
    audio.onerror = () => { if (run === this.run && this.audio === audio) this.fail("audio"); };
    this.audio = audio;
    this.follow = follow;
    if (this.state === "paused") return; // paused while it was being made: resume() plays it
    this.sound(audio, run);
  }

  // The audio playing, and the words followed while it plays. A pause or a stop before play()
  // settles rejects it (AbortError): that's not a failure.
  sound(audio, run) {
    audio.play().then(() => {
      if (run === this.run && this.audio === audio && this.state === "speaking") this.watch();
    }, (err) => {
      if (run === this.run && this.audio === audio && this.state === "speaking") this.fail(err.message);
    });
  }

  // One loop at a time: the frame waiting is always this.frame.
  watch() {
    cancelAnimationFrame(this.frame);
    const tick = () => {
      if (this.state !== "speaking" || !this.follow) return;
      this.follow();
      this.frame = requestAnimationFrame(tick);
    };
    this.frame = requestAnimationFrame(tick);
  }

  pause() {
    if (this.state !== "speaking") return;
    this.state = "paused";
    this.audio?.pause();
    cancelAnimationFrame(this.frame);
  }

  resume() {
    if (this.state !== "paused") return;
    this.state = "speaking";
    if (this.audio) this.sound(this.audio, this.run); // else still being made: play() goes on by itself
  }

  stop() {
    this.run += 1;
    this.clear();
  }

  clear() {
    this.state = "idle";
    cancelAnimationFrame(this.frame);
    if (this.audio) this.audio.pause();
    this.audio = null;
    for (const made of this.made.values()) made.then((m) => URL.revokeObjectURL(m.url), () => {});
    this.made.clear();
  }

  fail(error) {
    this.clear();
    this.onError?.(error);
  }
}
