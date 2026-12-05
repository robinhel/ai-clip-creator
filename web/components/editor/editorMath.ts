// Rena hjälpfunktioner för editorn. Tider är sekunder, positioner andelar 0-1, som i receptet.
import type { Cut, Recipe, RecipeWord, TextTrack } from "@/lib/recipe";

type Span = { start: number; end: number };
type Piece = readonly [number, number];

/** Ett ord räknas som struket när mer än halva ordet ligger i cuts (samma regel som servern). */
export function isCut(word: Span, cuts: Span[]): boolean {
  const len = word.end - word.start;
  const inside = cuts.reduce((sum, c) => sum + Math.max(0, Math.min(word.end, c.end) - Math.max(word.start, c.start)), 0);
  return len <= 0 ? cuts.some((c) => c.start <= word.start && word.start < c.end) : inside > len / 2;
}

/** Cuts för de markerade orden. Ord i följd blir ett intervall, så att luckan mellan dem också försvinner. */
export function wordsToCuts(words: Span[], indices: number[]): Cut[] {
  const sorted = [...new Set(indices)].filter((i) => words[i]).sort((a, b) => a - b);
  const cuts: Cut[] = [];
  for (const i of sorted) {
    const last = cuts.at(-1);
    if (last && sorted.includes(i - 1)) last.end = words[i].end;
    else cuts.push({ start: words[i].start, end: words[i].end, why: "ord" });
  }
  return cuts;
}

/** Cuts utan ordets intervall: ordet kommer tillbaka. Ett cut som täcker ordet delas i två. */
export function restoreSpan(cuts: Cut[], span: Span): Cut[] {
  return cuts.flatMap((c) => {
    if (c.end <= span.start || c.start >= span.end) return [c];
    const parts: Cut[] = [];
    if (c.start < span.start) parts.push({ ...c, end: span.start });
    if (c.end > span.end) parts.push({ ...c, start: span.end });
    return parts;
  });
}

/** Var den färdiga tiden t ligger: vilken bit och tiden i receptet (från source.in). */
export function locate(pieces: Piece[], t: number): { index: number; rel: number } {
  let left = Math.max(0, t);
  for (let i = 0; i < pieces.length; i++) {
    const [a, b] = pieces[i];
    if (left < b - a || i === pieces.length - 1) return { index: i, rel: Math.min(a + left, b) };
    left -= b - a;
  }
  return { index: 0, rel: 0 };
}

/** Den färdiga tiden när biten index spelas vid tiden rel (från source.in). */
export function outputAt(pieces: Piece[], index: number, rel: number): number {
  const before = pieces.slice(0, index).reduce((sum, [a, b]) => sum + b - a, 0);
  const [a, b] = pieces[index] ?? [0, 0];
  return before + Math.min(Math.max(rel - a, 0), b - a);
}

/** Längsta tid en sida syns efter sista ordets slut (kontraktet för pages). */
export const PAGE_HOLD_S = 0.8;

/** Sidan som syns vid tiden t: från första ordets start till nästa sidas start, högst 0,8 s efter sista ordet. */
export function pageAt<W extends Span>(pages: W[][][], t: number): W[][] | null {
  for (let i = 0; i < pages.length; i++) {
    const words = pages[i].flat();
    if (!words.length) continue;
    const next = pages[i + 1]?.flat()[0]?.start ?? Infinity;
    const end = Math.min(next, words.at(-1)!.end + PAGE_HOLD_S);
    if (words[0].start <= t && t < end) return pages[i];
  }
  return null;
}

type CaptionStyle = { spoken: string; active: string; upcoming: string };
export type Animation = "word-highlight" | "word-by-word" | "karaoke";

/** Ordets läge vid tiden t. Aktivt: från ordets start till nästa ords start på sidan (eller ordets slut). */
export function wordState(words: Span[], i: number, t: number): "said" | "active" | "upcoming" {
  if (t < words[i].start) return "upcoming";
  const next = words[i + 1];
  return t < (next ? next.start : words[i].end) ? "active" : "said";
}

/** Färgen för ordet, eller null när ordet inte syns (ord för ord, kommande). Ordets egen färg gäller i alla lägen. */
export function wordColor(
  state: "said" | "active" | "upcoming",
  style: CaptionStyle,
  animation: Animation,
  own?: string | null
): string | null {
  if (animation === "word-by-word" && state === "upcoming") return null;
  if (own) return own;
  if (animation === "karaoke") return state === "upcoming" ? style.upcoming : style.active;
  return state === "active" ? style.active : state === "said" ? style.spoken : style.upcoming;
}

/** Två lager ur ett fritt textlager, delat vid tiden t. null när t inte ligger inne i lagret. */
export function splitTrack(track: TextTrack, t: number, end: number, newId: string): [TextTrack, TextTrack] | null {
  const start = track.start ?? 0;
  const stop = track.end ?? end;
  if (t <= start + 0.05 || t >= stop - 0.05) return null;
  return [
    { ...track, end: t },
    { ...track, id: newId, start: t, end: track.end },
  ];
}

/** Flytta in-punkten. Tider i receptet räknas från source.in, så cuts, cold_open, ord och textlager flyttas lika
 * mycket åt andra hållet och ligger kvar på samma ställe i källan. */
export function moveIn(recipe: Recipe, nextIn: number): Recipe {
  const d = nextIn - recipe.source.in;
  if (!d) return recipe;
  const shift = <T extends Span>(s: T): T => ({ ...s, start: s.start - d, end: s.end - d });
  return {
    ...recipe,
    source: { ...recipe.source, in: nextIn },
    cuts: recipe.cuts.map(shift).filter((c) => c.end > 0),
    cold_open: recipe.cold_open ? [recipe.cold_open[0] - d, recipe.cold_open[1] - d] : null,
    tracks: recipe.tracks.map((tr) => {
      if (tr.type === "captions") return { ...tr, words: tr.words.map((w: RecipeWord) => shift(w)) };
      if (tr.type === "text" && !("role" in tr && tr.role)) {
        const t = tr as TextTrack;
        return {
          ...t,
          start: Math.max(0, (t.start ?? 0) - d),
          end: t.end == null ? t.end : Math.max(0.1, t.end - d),
        };
      }
      return tr;
    }),
  } as Recipe;
}

/** Värdet fäst vid mitten (0,5) när det ligger inom tröskeln. */
export function snapCenter(v: number, threshold = 0.02): { value: number; snapped: boolean } {
  return Math.abs(v - 0.5) <= threshold ? { value: 0.5, snapped: true } : { value: v, snapped: false };
}

/** En ruta i andelar som pixlar i källbilden, för kampanjens rutor (CampaignFacecam sparar pixlar). */
export function toPixels(rect: readonly number[], width: number, height: number): [number, number, number, number] {
  const [x, y, w, h] = rect;
  return [Math.round(x * width), Math.round(y * height), Math.round(w * width), Math.round(h * height)];
}

export const clamp = (v: number, lo: number, hi: number) => Math.min(Math.max(v, lo), hi);

/** Sekunder som 12.3 s eller 1:02.3. */
export function fmtTime(s: number): string {
  const m = Math.floor(s / 60);
  const rest = (s - m * 60).toFixed(1);
  return m ? `${m}:${rest.padStart(4, "0")}` : `${rest} s`;
}
