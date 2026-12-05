// Receptet i editorn: typerna och reglerna som också finns i campaign/recipe.py och campaign/recipe_ass.py.
// Tider i sekunder från source.in, positioner och storlekar som andelar 0-1. Samma regler här som i Python,
// så att förhandsvisningen och renderingen visar samma sak.

export type CutWhy = "ord" | "utfyllnad" | "paus" | "tystnad" | "hand";
export interface Cut {
  start: number;
  end: number;
  why: CutWhy;
}

/** Ordets egen stil. color gäller i alla lägen, scale 0.5-2. */
export interface WordStyle {
  color?: string;
  scale?: number;
}
export interface RecipeWord {
  text: string;
  start: number;
  end: number;
  style?: WordStyle;
}

/** [x, y, w, h] som andelar av källbilden. */
export type Box = [number, number, number, number];
export interface Layout {
  mode: "stacked" | "center" | "webcam" | "fit" | "zoom";
  webcam: Box | null;
  game: Box | null;
  split: number;
}

export type Animation = "word-highlight" | "word-by-word" | "karaoke";
export interface CaptionStyle {
  font: string;
  size: number;
  spoken: string;
  active: string;
  upcoming: string;
  stroke: string;
  stroke_width: number;
  shadow: boolean;
  box: string | null;
  uppercase: boolean;
}
export interface CaptionTrack {
  id: string;
  type: "captions";
  enabled: boolean;
  preset: string;
  words_per_page: number;
  max_lines: number;
  animation: Animation;
  position: { x: number; y: number };
  style: CaptionStyle;
  words: RecipeWord[];
}
export interface TextTrack {
  id: string;
  type: "text";
  /** headline, campaign_text: ritas av finish_clip på sin vanliga plats och går inte att flytta. */
  role?: "headline" | "campaign_text";
  text: string;
  start?: number;
  /** Saknas: syns till klippets slut. */
  end?: number;
  transform?: { x: number; y: number; scale: number; rotate: number };
  style?: { font: string; size: number; color: string; stroke: string };
}
export interface ImageTrack {
  id: string;
  type: "image";
  role?: "campaign_overlay";
  src: string;
}
export type Track = CaptionTrack | TextTrack | ImageTrack;

export interface Recipe {
  version: number;
  rendered_version: number | null;
  clip_id: number;
  source: {
    kind: "vod" | "raw";
    file: string;
    in: number;
    out: number;
    min: number;
    max: number;
    offset: number | null;
    width: number;
    height: number;
    fps: number;
  };
  format: { width: number; height: number; fps: number };
  layout: Layout;
  cuts: Cut[];
  cold_open: [number, number] | null;
  tracks: Track[];
}

/** En regel i regelpanelen. target: spårets id, "cuts" eller null. */
export interface Rule {
  id: string;
  level: "red" | "green";
  text: string;
  target: string | null;
}
export interface RuleCheck {
  ok: boolean;
  rules: Rule[];
}

/** En undertextmall från GET /campaign/edit/presets. */
export interface Preset {
  id: string;
  name: string;
  animation: Animation;
  words_per_page: number;
  max_lines: number;
  style: CaptionStyle;
}
export type SafeZone = { x: [number, number]; y: [number, number] };
export interface PresetList {
  presets: Preset[];
  fonts: { name: string; url: string }[];
  safe_zones: Record<string, SafeZone>;
}

/** En sparad mall (klippdata/editor_mallar.json). part: captions och/eller layout. */
export interface EditTemplate {
  id: string;
  name: string;
  part: {
    captions?: Partial<Pick<CaptionTrack, "preset" | "words_per_page" | "max_lines" | "animation" | "position" | "style">>;
    layout?: Layout;
  };
}

/** Ett kort i fliken Editing (GET /campaign/editing). */
export interface EditingItem {
  clip_id: number;
  title: string;
  profile: string;
  vod_id: string;
  length_s: number;
  score: number | null;
  state: "not_opened" | "started" | "rendering";
  version: number;
}

/** Svaret från PUT /edit, POST /editing och GET /edit (recipe och check). */
export interface RecipeResponse {
  recipe: Recipe;
  check: RuleCheck;
}

/** Säker zon per plattform. rule: snittet, som regeln använder. */
export const SAFE_ZONES: Record<"tiktok" | "reels" | "shorts" | "rule", SafeZone> = {
  tiktok: { x: [0.04, 0.84], y: [0.09, 0.78] },
  reels: { x: [0.04, 0.88], y: [0.1, 0.8] },
  shorts: { x: [0.04, 0.86], y: [0.08, 0.8] },
  rule: { x: [0.04, 0.84], y: [0.1, 0.78] },
};

// Samma som campaign/timemap.py.
export const FILLERS = new Set(["um", "uh", "uhm", "umm", "uhh", "erm", "er", "ehm", "eh", "hmm", "hm", "mm", "mhm"]);
export const FILLER_MAX_S = 1.2;
export const PAD_S = 0.15;
export const PAUSE_S = 0.6;
const MIN_CUT_S = 0.02;
const TOUCH_S = 0.001;
const PAGE_GAP_S = 0.5;
const PAGE_HOLD_S = 0.8;
const LINE_CHARS = 14;
// 0,7 - 0,2 är 0,4999… i flyttal; samma marginal som timemap.EPS.

const round6 = (t: number) => Math.round(t * 1e6) / 1e6;
const frame = (t: number, fps: number) => round6(Math.round(t * fps) / fps);
const overlap = (a: { start: number; end: number }, s: number, e: number) => Math.max(0, Math.min(a.end, e) - Math.max(a.start, s));

export const clipDuration = (recipe: Recipe) => recipe.source.out - recipe.source.in;

export function captionTrack(recipe: Recipe): CaptionTrack | undefined {
  return recipe.tracks.find((t): t is CaptionTrack => t.type === "captions");
}

/** Sorterade intervall inom 0..duration, utan för korta, ihopslagna när de överlappar eller rör vid varandra. */
export function normalizeCuts(cuts: Cut[], duration: number): Cut[] {
  const out: Cut[] = [];
  const sorted = cuts
    .map((c) => ({ ...c, start: Math.max(0, c.start), end: Math.min(duration, c.end) }))
    .filter((c) => c.end - c.start >= MIN_CUT_S)
    .sort((a, b) => a.start - b.start);
  for (const cut of sorted) {
    const last = out.at(-1);
    if (last && cut.start - last.end <= TOUCH_S) last.end = Math.max(last.end, cut.end);
    else out.push({ ...cut });
  }
  return out;
}

/** Delarna av 0..duration som inte ligger i cuts, på hela bildrutor. cold_open först. */
export function keptPieces(recipe: Recipe): [number, number][] {
  const fps = recipe.source.fps;
  const duration = clipDuration(recipe);
  const pieces: [number, number][] = [];
  let at = 0;
  for (const cut of normalizeCuts(recipe.cuts, duration)) {
    if (cut.start > at) pieces.push([at, cut.start]);
    at = cut.end;
  }
  if (at < duration) pieces.push([at, duration]);
  const main = pieces.map(([s, e]) => [frame(s, fps), frame(e, fps)] as [number, number]).filter(([s, e]) => e > s);
  const cold = recipe.cold_open && ([frame(recipe.cold_open[0], fps), frame(recipe.cold_open[1], fps)] as [number, number]);
  return cold && cold[1] > cold[0] ? [cold, ...main] : main;
}

export function recipeLength(recipe: Recipe): number {
  return round6(keptPieces(recipe).reduce((sum, [s, e]) => sum + e - s, 0));
}

/** Ett ord är borttaget när mer än halva ordet ligger i cuts. */
function isCut(word: RecipeWord, cuts: Cut[]): boolean {
  return cuts.reduce((sum, c) => sum + overlap(word, c.start, c.end), 0) > (word.end - word.start) / 2;
}

/** Orden på det färdiga klippets tidslinje, som timemap.move_words. Cold openens ord visas två gånger. */
export function outputWords(recipe: Recipe): RecipeWord[] {
  const words = captionTrack(recipe)?.words ?? [];
  const pieces = keptPieces(recipe);
  const offsets = [0];
  for (const [s, e] of pieces) offsets.push(offsets.at(-1)! + e - s);
  const place = (w: RecipeWord, i: number): RecipeWord => {
    const [s, e] = pieces[i];
    return { ...w, start: round6(offsets[i] + Math.max(w.start, s) - s), end: round6(offsets[i] + Math.min(w.end, e) - s) };
  };
  const first = recipe.cold_open && pieces.length > 0 && pieces[0][0] === frame(recipe.cold_open[0], recipe.source.fps) ? 1 : 0;
  const out = first ? words.filter((w) => overlap(w, ...pieces[0]) > 0).map((w) => place(w, 0)) : [];
  const cuts = normalizeCuts(recipe.cuts, clipDuration(recipe));
  for (const w of words) {
    if (isCut(w, cuts)) continue;
    let best = -1;
    for (let i = first; i < pieces.length; i++) if (best < 0 || overlap(w, ...pieces[i]) > overlap(w, ...pieces[best])) best = i;
    if (best >= 0 && overlap(w, ...pieces[best]) > 0) out.push(place(w, best));
  }
  return out;
}

/** Tiden t på det färdiga klippet som tid i källfilen (source.in + tid i klippet), för videon i spelaren. */
export function sourceTime(recipe: Recipe, t: number): number {
  const pieces = keptPieces(recipe);
  let at = 0;
  for (const [s, e] of pieces) {
    if (t < at + e - s) return round6(recipe.source.in + s + Math.max(0, t - at));
    at += e - s;
  }
  return round6(recipe.source.in + (pieces.at(-1)?.[1] ?? 0));
}

/** Omvänt mot sourceTime: tiden i källfilen som tid på det färdiga klippet. null: tiden är bortklippt.
 * Cold openen räknas inte: spelaren går genom huvuddelen. */
export function outputTime(recipe: Recipe, sourceT: number): number | null {
  const pieces = keptPieces(recipe);
  const t = sourceT - recipe.source.in;
  let at = 0;
  for (const [i, [s, e]] of pieces.entries()) {
    if (!(recipe.cold_open && i === 0) && t >= s && t < e) return round6(at + t - s);
    at += e - s;
  }
  return null;
}

/** Index för ordet som sägs vid t. -1: inget. */
export function wordAt(words: RecipeWord[], t: number): number {
  return words.findIndex((w) => w.start <= t && t < w.end);
}

const isFiller = (w: RecipeWord) => FILLERS.has(w.text.toLowerCase().replace(/[^\p{L}\p{N}_]/gu, "")) && w.end - w.start <= FILLER_MAX_S;

/** Utfyllnadsorden som cuts. */
export function fillerCuts(recipe: Recipe): Cut[] {
  return (captionTrack(recipe)?.words ?? []).filter(isFiller).map((w) => ({ start: w.start, end: w.end, why: "utfyllnad" }));
}

/** Luckor över 0,6 s mellan två ord, utom 0,15 s på varje sida. */
export function pauseCuts(recipe: Recipe): Cut[] {
  const words = captionTrack(recipe)?.words ?? [];
  return words.slice(1).flatMap((w, i): Cut[] =>
    w.start - words[i].end > PAUSE_S ? [{ start: round6(words[i].end + PAD_S), end: round6(w.start - PAD_S), why: "paus" }] : []
  );
}

const withCuts = (recipe: Recipe, cuts: Cut[]): Recipe => ({
  ...recipe,
  cuts: normalizeCuts([...recipe.cuts, ...cuts], clipDuration(recipe)),
});

/** Stryk orden med de här indexen i undertextens ord. */
export function cutWords(recipe: Recipe, indices: number[]): Recipe {
  const words = captionTrack(recipe)?.words ?? [];
  return withCuts(recipe, indices.filter((i) => words[i]).map((i) => ({ start: words[i].start, end: words[i].end, why: "ord" })));
}

/** Ta bort utfyllnadsord: ett recept, alltså ett steg i historiken. */
export const removeFillers = (recipe: Recipe) => withCuts(recipe, fillerCuts(recipe));
/** Korta pauser: ett steg. */
export const shortenPauses = (recipe: Recipe) => withCuts(recipe, pauseCuts(recipe));

/** Sidor, rader och ord. Ny sida vid words_per_page ord eller en lucka på minst 0,5 s. En sida över 14 tecken
 * delas i två rader vid ordet ceil(n/2) när max_lines är 2. */
export function pages(words: RecipeWord[], wordsPerPage: number, maxLines: number): RecipeWord[][][] {
  const groups: RecipeWord[][] = [];
  for (const [i, w] of words.entries()) {
    const page = groups.at(-1);
    if (!page || page.length >= wordsPerPage || w.start - words[i - 1].end >= PAGE_GAP_S - 1e-6) groups.push([w]);
    else page.push(w);
  }
  return groups.map((page) => {
    const text = page.map((w) => w.text).join(" ");
    const half = Math.ceil(page.length / 2);
    return maxLines >= 2 && text.length > LINE_CHARS && page.length > 1 ? [page.slice(0, half), page.slice(half)] : [page];
  });
}

/** När varje sida visas: från första ordets start till nästa sidas start, men högst 0,8 s efter sista ordets slut. */
export function pageTimes(list: RecipeWord[][][]): { start: number; end: number }[] {
  return list.map((page, i) => {
    const words = page.flat();
    const hold = round6(words.at(-1)!.end + PAGE_HOLD_S);
    const next = list[i + 1]?.[0][0].start;
    return { start: words[0].start, end: next === undefined ? hold : Math.min(next, hold) };
  });
}

/** Ordets färg vid tiden t enligt animationen. null: ordet syns inte än (word-by-word). */
export function wordColor(track: CaptionTrack, word: RecipeWord, t: number): string | null {
  const phase = t >= word.end ? "spoken" : t >= word.start ? "active" : "upcoming";
  if (track.animation === "word-by-word" && phase === "upcoming") return null;
  if (word.style?.color) return word.style.color;
  if (track.animation === "karaoke") return phase === "upcoming" ? track.style.upcoming : track.style.active;
  return track.style[phase];
}

// --- Ångra och gör om ---

/** lastMerge: nyckeln för senaste apply. Samma nyckel i följd blir ett steg (till exempel en dragning). */
export type History = { past: Recipe[]; present: Recipe; future: Recipe[]; lastMerge?: string };
export type HistoryAction =
  | { type: "apply"; recipe: Recipe; merge?: string }
  | { type: "undo" }
  | { type: "redo" }
  | { type: "reset"; recipe: Recipe };

const HISTORY_MAX = 200;

export const newHistory = (recipe: Recipe): History => ({ past: [], present: recipe, future: [] });

// Ångra och gör om behåller den sparade versionen, så att nästa PUT har rätt base_version.
const keepVersion = (recipe: Recipe, now: Recipe): Recipe => ({ ...recipe, version: now.version, rendered_version: now.rendered_version });

export function historyReducer(state: History, action: HistoryAction): History {
  switch (action.type) {
    case "apply":
      if (action.merge && action.merge === state.lastMerge) return { ...state, present: action.recipe };
      return { past: [...state.past, state.present].slice(-HISTORY_MAX), present: action.recipe, future: [], lastMerge: action.merge };
    case "undo": {
      const prev = state.past.at(-1);
      if (!prev) return state;
      return { past: state.past.slice(0, -1), present: keepVersion(prev, state.present), future: [state.present, ...state.future] };
    }
    case "redo": {
      const [next, ...rest] = state.future;
      if (!next) return state;
      return { past: [...state.past, state.present], present: keepVersion(next, state.present), future: rest };
    }
    case "reset":
      // Servern svarade: det normaliserade receptet ersätter present utan att bli ett nytt steg.
      return { ...state, present: action.recipe };
  }
}
