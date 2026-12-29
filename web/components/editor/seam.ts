// Rubriken i split: svart text i en vit ruta mitt på skarven. Måtten i px av 1080x1920 och radbrytningen är samma som
// serverns, så att förhandsvisningen visar det som bränns in.
import poppins from "./poppinsWidths.json";

export const SEAM_Y = 0.5;
export const SEAM_BOX = { width: 734, padX: 24, padY: 20, radius: 14 };
const SIZES = [60, 56, 52, 48]; // den största som ger högst två rader, annars tre rader i den minsta
const SMALLEST = SIZES[SIZES.length - 1];
const LINE = 1.17; // radavståndet, gånger storleken
export const SEAM_HEADLINE = { minWords: 3, maxWords: 14, maxChars: 75, lines: 3 };

const TEXT_WIDTH = SEAM_BOX.width - 2 * SEAM_BOX.padX;
const EM = poppins.units_per_em;
const EMOJI_UNITS = 1245; // Notos bredd, 135,71875 / 109 em
export const EMOJI_EM = EMOJI_UNITS / EM;
const MAX_EMOJI = 2;
// Som EMOJI i campaign/rubrik.py.
const ONE = "[\\u{1f000}-\\u{1faff}\\u2600-\\u27bf\\u2b00-\\u2bff]";
const EMOJI = new RegExp(`([\\u{1f1e6}-\\u{1f1ff}]{2}|${ONE}(?:[\\ufe0f\\u{1f3fb}-\\u{1f3ff}]|\\u200d${ONE})*)`, "gu");
const NO_GLYPH = /[\u{10000}-\u{10ffff}\u2190-\u2bff\u200d\u20e3\ufe0f]/gu;

const WIDTHS: Record<string, number> = poppins.widths;
const WIDEST = Math.max(...Object.values(WIDTHS));

/** Texten som den bränns in, som hook_clean på servern. Bara emoji ger "". */
function clean(text: string): string {
  const parts = text.replace(/[\x00-\x1f]/g, " ").split(EMOJI); // varannan del är en emoji
  const shown = parts.map((part, i) => (i % 2 ? (i < 2 * MAX_EMOJI ? part : "") : part.replace(NO_GLYPH, "")));
  return shown.some((part, i) => i % 2 === 0 && part.trim()) ? shown.join("").split(/\s+/).filter(Boolean).join(" ") : "";
}

/** Raden delad i text och emoji: varannan del, med start i text, är en emoji. */
export const lineParts = (line: string): string[] => line.split(EMOJI);

/** Radens bredd i typsnittets enheter: heltal utan kerning, så att servern och webben alltid får samma svar. */
const unitsOf = (line: string): number =>
  lineParts(line).reduce((sum, part, i) => sum + (i % 2 ? EMOJI_UNITS : [...part].reduce((w, char) => w + (WIDTHS[char] ?? WIDEST), 0)), 0);

const widest = (lines: string[]) => Math.max(...lines.map(unitsOf));

/** Ett ord som ensamt är för brett delas. */
function splitWord(word: string, limit: number): string[] {
  const parts = [""];
  for (const char of word) {
    if (parts.at(-1) && unitsOf(parts.at(-1) + char) > limit) parts.push("");
    parts[parts.length - 1] += char;
  }
  return parts;
}

/** Alla rader uppifrån: så många ord som ryms på limit enheter. text är redan ren (clean). */
function wrap(text: string, limit: number): string[] {
  const lines: string[] = [];
  for (const word of text.split(" ").filter(Boolean)) {
    const joined = `${lines.at(-1)} ${word}`;
    if (lines.length && unitsOf(joined) <= limit) lines[lines.length - 1] = joined;
    else lines.push(...splitWord(word, limit));
  }
  return lines;
}

/** Lika många rader med så smal bredaste rad som det går, när den sista är ett ensamt ord eller en emoji. */
function balance(text: string, lines: string[]): string[] {
  if (lines.length < 2 || lines.at(-1)!.includes(" ")) return lines;
  let best = lines;
  let next = lines;
  while (next.length === lines.length && next.join(" ") === text) {
    best = next;
    next = wrap(text, widest(best) - 1);
  }
  return best;
}

/** Den sista raden kortad ord för ord med … sist, som _with_ellipsis på servern. */
function ellipsis(line: string, limit: number): string {
  let last = line;
  while (last && unitsOf(`${last}…`) > limit) last = last.includes(" ") ? last.slice(0, last.lastIndexOf(" ")) : last.slice(0, -1);
  return `${last}…`;
}

const limitAt = (size: number) => Math.floor((TEXT_WIDTH * EM) / size);

export type SeamBox = { lines: string[]; size: number; line: number; width: number; height: number };

/** Rubrikrutan i px av 1080x1920: raderna, storleken, radavståndet och måtten. null: ingen rubrik, ingen ruta. */
export function seamBox(headline: string): SeamBox | null {
  const text = clean(headline);
  if (!text) return null;
  const fits = (size: number) => {
    const lines = wrap(text, limitAt(size));
    return lines.length <= 2 && lines.join(" ") === text; // annars är ett ord delat
  };
  const size = SIZES.find(fits) ?? SMALLEST;
  const all = wrap(text, limitAt(size));
  const max = SEAM_HEADLINE.lines;
  const lines = all.length > max ? [...all.slice(0, max - 1), ellipsis(all[max - 1], limitAt(size))] : balance(text, all);
  const line = Math.round(size * LINE);
  const width = 2 * Math.ceil(((widest(lines) * size) / EM + 2 * SEAM_BOX.padX) / 2);
  return { lines, size, line, width, height: lines.length * line + 2 * SEAM_BOX.padY };
}

/** Rutans över- och underkant, andelar av höjden. null: ingen ruta. */
export function seamSpan(text: string): [number, number] | null {
  const box = seamBox(text);
  return box && [SEAM_Y - box.height / 2 / 1920, SEAM_Y + box.height / 2 / 1920];
}

/** Ord och tecken i rubriken, och felet mot gränserna i split. Emoji är inget ord, som headline_problems på servern. */
export function headlineCount(text: string): { words: number; chars: number; problem: string | null } {
  const { minWords, maxWords, maxChars, lines } = SEAM_HEADLINE;
  const words = text.replace(EMOJI, " ").split(/\s+/).filter((w) => /[\p{L}\p{N}_]/u.test(w)).length;
  const chars = [...text].length;
  const problem =
    words < minWords ? `Use at least ${minWords} words.`
    : words > maxWords ? `Use at most ${maxWords} words.`
    : chars > maxChars ? `Use at most ${maxChars} characters.`
    : wrap(clean(text), limitAt(SMALLEST)).length > lines ? "The text does not fit on three lines."
    : null;
  return { words, chars, problem };
}
