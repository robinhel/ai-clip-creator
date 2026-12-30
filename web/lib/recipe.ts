// Receptet i editorn: typerna och reglerna som också finns i campaign/recipe.py och campaign/recipe_ass.py.
// Tider i sekunder från source.in, positioner och storlekar som andelar 0-1. Samma regler här som i Python,
// så att förhandsvisningen och renderingen visar samma sak.

export type CutWhy = "ord" | "utfyllnad" | "paus" | "tystnad" | "hand";
/** Övergång på en skarv: fade genom svart 0,2 s, flash vitt 0,1 s. Klippets längd ändras inte. */
export type Transition = "none" | "fade" | "flash";
export interface Cut {
  start: number;
  end: number;
  why: CutWhy;
  transition?: Transition;
  /** Övergången lades in av effekterna. */
  fx?: true;
}

/** Kurvan mellan en nyckelbild och nästa: in = u², out = 1-(1-u)², in-out = 3u²-2u³. */
export type Ease = "linear" | "in" | "out" | "in-out";
/** Nyckelbild för text, undertext och media. t från source.in. Ett värde som saknas tas från spårets transform. */
export interface Keyframe {
  t: number;
  x?: number;
  y?: number;
  scale?: number;
  rotate?: number;
  opacity?: number;
  ease?: Ease;
}
/** Zoom och panorering: x och y är mitten av det som visas, andelar av den färdiga bilden. zoom 1 är hela bilden. */
export interface LayoutKeyframe {
  t: number;
  zoom?: number;
  x?: number;
  y?: number;
  ease?: Ease;
  /** Lades in av effekterna. */
  fx?: true;
}
export interface Transform {
  x: number;
  y: number;
  scale: number;
  rotate: number;
  opacity?: number;
}

/** Ordets egen stil. color gäller i alla lägen, scale 0.5-2. */
export interface WordStyle {
  color?: string;
  scale?: number;
  /** Lades in av effekterna. */
  fx?: true;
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
  mode: "stacked" | "center" | "webcam" | "fit" | "zoom" | "face" | "square" | "split";
  webcam: Box | null;
  game: Box | null;
  split: number;
  /** split: filen i biblioteket som går i undre halvan. null eller saknas: den första. */
  background?: string | null;
  keyframes?: LayoutKeyframe[];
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
  /** Bara x, y, scale och opacity. */
  keyframes?: Keyframe[];
}

export interface TextAnimation {
  in: "none" | "fade" | "pop" | "slide-up" | "typewriter";
  out: "none" | "fade" | "pop" | "slide-down";
  duration: number;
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
  transform?: Transform;
  style?: { font: string; size: number; color: string; stroke: string };
  keyframes?: Keyframe[];
  animation?: TextAnimation;
  /** "effects": lades in av effekterna. */
  group?: string;
}
export interface ImageTrack {
  id: string;
  type: "image";
  role?: "campaign_overlay";
  src: string;
}
/** Musik ur biblioteket. start från source.in, offset är var i låten den börjar. end null: till klippets slut. */
export interface MusicTrack {
  id: string;
  type: "music";
  src: string;
  start: number;
  end: number | null;
  offset: number;
  volume: number;
  duck: boolean;
  fade_in: number;
  fade_out: number;
}
/** Ljudeffekt ur biblioteket, spelas en gång från start. */
export interface SfxTrack {
  id: string;
  type: "sfx";
  src: string;
  start: number;
  volume: number;
  /** "effects": lades in av fliken Effects eller kampanjens val. */
  group?: string;
}
/** B-roll eller bild ovanpå videon mellan start och slut. scale 1 är hela bildens bredd. Video är tyst. end null: till klippets slut. */
export interface MediaTrack {
  id: string;
  type: "media";
  kind: "image" | "video";
  src: string;
  start: number;
  end: number | null;
  transform: Transform;
  keyframes?: Keyframe[];
  /** "montage": en bit i montaget. Tidslinjen visar alla bitar i en grupp på en rad. */
  group?: string;
}
export type Track = CaptionTrack | TextTrack | ImageTrack | MusicTrack | SfxTrack | MediaTrack;

/** En låt i kampanjens mapp musik/<kampanj>/ (GET /campaign/music). id är "<kampanj>/<fil>".
 * license, mood och bpm kommer ur musik/index.json; null när filen inte har någon rad där. */
export interface MusicTrackInfo {
  id: string;
  title: string;
  file: string;
  mood: string | null;
  bpm: number | null;
  license: string | null;
  source_url: string | null;
  duration_s: number;
  url: string;
}
export interface MusicLibrary {
  tracks: MusicTrackInfo[];
  moods: string[];
}
/** En uppladdad fil för media (GET /campaign/clips/{id}/edit/media). */
export interface MediaFile {
  src: string;
  kind: "image" | "video";
  width: number;
  height: number;
  duration_s: number | null;
  url: string;
}

/** full: effekter genom hela klippet. moments: högst två ögonblick. */
export type EffectsLevel = "full" | "moments";

/** En bakgrundsvideo i biblioteket (GET /campaign/backgrounds), för läget split. */
export interface BackgroundFile {
  file: string;
  title: string;
  duration_s: number;
  url: string;
}

export interface Recipe {
  /** 2 när version 2 sparade receptet. Saknas: version 1. */
  schema?: number;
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
  /** Där är källans ljud tyst, [start, end] från source.in. Saknas: inget tyst. */
  mute?: [number, number][];
  /** Nivån på effekterna som ligger i receptet. Saknas: inga, eller inlagda före nivåerna. */
  effects_level?: EffectsLevel;
}

/** En regel i regelpanelen. target: spårets id, "cuts" eller null. yellow är en varning och stoppar inte Done. */
export interface Rule {
  id: string;
  level: "red" | "yellow" | "green";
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
  id: number;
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
  /** null när receptet saknas. */
  length_s: number | null;
  score: number | null;
  state: "not_opened" | "started" | "rendering";
  version: number | null;
}

/** Svaret från PUT /edit, POST /editing och GET /edit (recipe och check). */
export interface RecipeResponse {
  recipe: Recipe;
  check: RuleCheck;
  /** Gula råd efter sparandet (PUT /edit). Saknas hos äldre servrar. */
  advice?: string[];
}

/** Råden som visas efter en sparning: svarets råd, annars de som redan visas. */
export const adviceAfterSave = (shown: string[], res: Pick<RecipeResponse, "advice">) => res.advice ?? shown;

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
/** Närmaste bildruta. En halv bildruta går till jämnt tal, som Pythons round i timemap._frame. */
const frame = (t: number, fps: number) => {
  const at = t * fps;
  const up = Math.round(at);
  return round6((up - at === 0.5 && up % 2 ? up - 1 : up) / fps);
};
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
export function isCut(word: RecipeWord, cuts: Cut[]): boolean {
  return cuts.reduce((sum, c) => sum + overlap(word, c.start, c.end), 0) > (word.end - word.start) / 2;
}

/** Undertextens ord utom de som börjar inom mute: de hörs och visas inte, som vid renderingen. */
const spokenWords = (recipe: Recipe): RecipeWord[] => (captionTrack(recipe)?.words ?? []).filter((w) => !mutedAt(recipe.mute, w.start));

/** Orden på det färdiga klippets tidslinje, som timemap.move_words. Cold openens ord visas två gånger. */
export function outputWords(recipe: Recipe): RecipeWord[] {
  const words = spokenWords(recipe);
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

const isFiller = (w: RecipeWord) => FILLERS.has(w.text.toLowerCase().replace(/[^\p{L}\p{N}_]/gu, "")) && w.end - w.start <= FILLER_MAX_S;

/** Utfyllnadsorden som cuts. */
export function fillerCuts(recipe: Recipe): Cut[] {
  return spokenWords(recipe).filter(isFiller).map((w) => ({ start: w.start, end: w.end, why: "utfyllnad" }));
}

/** Luckor över 0,6 s mellan två ord, utom 0,15 s på varje sida. */
export function pauseCuts(recipe: Recipe): Cut[] {
  const words = spokenWords(recipe);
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

// --- Nyckelbilder (samma formler som campaign/recipe.py value_at och ease) ---

export const MAX_KEYFRAMES = 200;
const SAME_T = 1e-3;

export function ease(kind: Ease | undefined, u: number): number {
  const x = Math.min(1, Math.max(0, u));
  if (kind === "in") return x * x;
  if (kind === "out") return 1 - (1 - x) * (1 - x);
  if (kind === "in-out") return 3 * x * x - 2 * x * x * x;
  return x;
}

/** Sorterade efter t. Två med samma t: den sista vinner. */
function sortedKeyframes<K extends { t: number }>(list: readonly K[]): K[] {
  const out: K[] = [];
  for (const kf of [...list].sort((a, b) => a.t - b.t)) {
    if (out.length && out.at(-1)!.t === kf.t) out[out.length - 1] = kf;
    else out.push(kf);
  }
  return out;
}

/** Värdena vid t: före första nyckelbilden gäller den första, efter sista den sista, mellan dem kurvan på den första. */
export function valueAt<B extends object, K extends { t: number; ease?: Ease }>(keyframes: readonly K[] | undefined, base: B, t: number): B {
  const list = sortedKeyframes(keyframes ?? []);
  if (!list.length) return { ...base };
  const get = (kf: K, key: string): number => ((kf as Record<string, unknown>)[key] as number | undefined) ?? (base as Record<string, number>)[key];
  const i = list.findIndex((kf) => kf.t > t);
  const out = { ...base } as Record<string, unknown>;
  for (const key of Object.keys(base)) {
    if (typeof out[key] !== "number") continue;
    if (i === 0) out[key] = get(list[0], key);
    else if (i < 0) out[key] = get(list.at(-1)!, key);
    else {
      const [a, b] = [list[i - 1], list[i]];
      const u = ease(a.ease, (t - a.t) / (b.t - a.t));
      out[key] = get(a, key) + (get(b, key) - get(a, key)) * u;
    }
  }
  return out as B;
}

/** Lägg till eller byt nyckelbilden vid kf.t (inom 1 ms). Högst MAX_KEYFRAMES: en ny utöver det läggs inte till. */
export function setKeyframe<K extends { t: number }>(list: readonly K[] | undefined, kf: K): K[] {
  const rest = (list ?? []).filter((k) => Math.abs(k.t - kf.t) >= SAME_T);
  if (rest.length >= MAX_KEYFRAMES) return [...(list ?? [])];
  return sortedKeyframes([...rest, kf]);
}

export function removeKeyframe<K extends { t: number }>(list: readonly K[] | undefined, t: number): K[] {
  return (list ?? []).filter((k) => Math.abs(k.t - t) >= SAME_T);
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

/** Om källans ljud är tyst vid tiden rel (från source.in). */
export const mutedAt = (mute: [number, number][] | undefined, rel: number) => (mute ?? []).some(([a, b]) => a <= rel && rel < b);

/** Byt bild: en annan fil på samma plats och tid. */
export const swapMedia = (track: MediaTrack, file: MediaFile): MediaTrack => ({ ...track, src: file.src, kind: file.kind });

/** Filerna Byt bild visar: inte de som en annan bit i montaget redan använder, så att samma bild inte kommer två gånger. */
export function swapChoices(files: MediaFile[], tracks: Track[], track: MediaTrack): MediaFile[] {
  const used = new Set(tracks.filter((tr) => tr.type === "media" && tr.group === "montage" && tr.id !== track.id).map((tr) => (tr as MediaTrack).src));
  return files.filter((f) => !used.has(f.src));
}

/** Mediaspårens rader i tidslinjen: montagets bitar på en rad (först), annan media en rad var. */
export function mediaLanes(tracks: Track[]): { montage: boolean; tracks: MediaTrack[] }[] {
  const all = tracks.filter((tr): tr is MediaTrack => tr.type === "media");
  const montage = all.filter((tr) => tr.group === "montage");
  const rest = all.filter((tr) => tr.group !== "montage").map((tr) => ({ montage: false, tracks: [tr] }));
  return montage.length ? [{ montage: true, tracks: montage }, ...rest] : rest;
}
