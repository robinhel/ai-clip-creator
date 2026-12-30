// Rena funktioner för fliken Effects. Relativa importer, så att vitest kan köra dem utan alias.
import { captionTrack, isCut, keptPieces, valueAt, type Cut, type EffectsLevel, type Layout, type LayoutKeyframe, type Recipe, type RecipeWord, type SfxTrack, type TextTrack, type Track, type Transition, type WordStyle } from "../../lib/recipe";
import { relToOutput } from "./editorMath";

const NEAR_S = 1; // längre från närmaste ord än så: smällen hör inte till några ord
const GAP_S = 0.5;
const WORDS_MAX = 4;
const EDGE_S = 0.05; // bitarna börjar på hela bildrutor, så ett ljud kan ligga lite utanför sin bit
const END_S = 0.021; // en halv bildruta: ett ord som stryks börjar där biten före slutar, och där hörs inte ordet
const OFF_S = 0.1; // så mycket får risern sluta efter att smällen har börjat
const JUMP = 0.01; // så mycket får zoomen skilja mellan två bitar
const SAME_S = 0.15; // det som börjar så nära varandra är en effekt
const SMALL_LOST = 3; // så många små effekter i bortklippta delar innan raden visas
const MOMENTS_MAX = 3;

/** Risernas längd i sekunder, samma som RISERS i campaign/effektljud.py. */
const RISERS: Record<string, number> = { "riser-short.wav": 0.8, "riser-medium.wav": 1.2, "riser-long.wav": 1.8 };

const KINDS = { riser: "Riser", small: "Hit", whoosh: "Whoosh", pop: "Pop", tick: "Tick", ding: "Ding", thud: "Thud" } as const;
export type EffectKind = (typeof KINDS)[keyof typeof KINDS];

const effectTracks = (recipe: Recipe) => recipe.tracks.filter((tr): tr is SfxTrack => tr.type === "sfx" && tr.group === "effects");

/** Textlagren som effekterna lade in. */
export const effectTexts = (recipe: Recipe) => recipe.tracks.filter((tr): tr is TextTrack => tr.type === "text" && tr.group === "effects");

/** Effektljuden ligger i appens egen mapp (FOLDER i campaign/effektljud.py). */
export const isEffectSound = (id: string) => id.startsWith("_effekter/");

/** Effektljudets sort ur filnamnet. null: ett annat ljud. */
export const effectKind = (id: string): EffectKind | null =>
  isEffectSound(id) ? (KINDS[id.split("/").at(-1)!.split(/[-.]/)[0] as keyof typeof KINDS] ?? null) : null;

const MARK_X = 0.500001; // märket på nyckelbilder från före fältet fx, samma som i campaign/effekter.py

export const isEffectKey = (k: LayoutKeyframe) => !!k.fx || (k.x === MARK_X && k.ease === "in-out");

/** Effekternas egna nyckelbilder. */
const zoomKeys = (recipe: Recipe) => (recipe.layout?.keyframes ?? []).filter(isEffectKey);

/** Bildens rörelser var för sig: från nyckelbilden med zoom 1 där bilden börjar växa, till den där den är hel igen.
 * Börjar nästa rörelse på samma nyckelbild ligger den i båda. */
function movements(keyframes: LayoutKeyframe[]): LayoutKeyframe[][] {
  const keys = keyframes.filter(isEffectKey);
  const zoom = (i: number) => keys[i]?.zoom ?? 1;
  const starts = keys.flatMap((_, i) => (!i || (zoom(i) === 1 && zoom(i + 1) > 1) ? [i] : []));
  return starts.map((start, n) => {
    const next = starts[n + 1] ?? keys.length;
    return keys.slice(start, zoom(next - 1) > 1 ? next + 1 : next);
  });
}

function unmarked<T extends { fx?: true }>(marked: T): T {
  const out = { ...marked };
  delete out.fx;
  return out;
}

/** Nyckelbilderna när Robin har ändrat dem från before till after. Det han har rört blir hans eget, och hela rörelsen
 * runt det. Annars kan Remove the effects ta bort en del av rörelsen, och klippet blir kvar inzoomat. */
export function ownZoom(before: LayoutKeyframe[], after: LayoutKeyframe[]): LayoutKeyframe[] {
  const [old, left] = [new Set(before), new Set(after)];
  const added = after.filter((k) => !old.has(k));
  const touched = (keys: LayoutKeyframe[]) => keys.some((k) => !left.has(k)) || added.some((k) => keys[0].t <= k.t && k.t <= keys.at(-1)!.t);
  const own = new Set([...added, ...movements(before).filter(touched).flat()]);
  return after.map((k) => (own.has(k) ? { ...unmarked(k), ...(k.x === MARK_X && { x: 0.5 }) } : k));
}

/** Ordet med Robins egen färg eller storlek. */
export const withWordStyle = (word: RecipeWord, patch: WordStyle): RecipeWord => ({ ...word, style: unmarked({ ...word.style, ...patch }) });

/** Ordet färgat som nyckelord. Ett effektord tappar också effektens storlek, för märket som tar bort den försvinner. */
export const withKeyword = (word: RecipeWord, color: string): RecipeWord => (word.style?.fx ? { ...word, style: { color } } : withWordStyle(word, { color }));

/** Spåret efter Robins ändring: ett av effekternas spår blir hans eget. */
export function ownTrack<T extends Track>(before: T, after: T): T {
  if (!("group" in after) || after.group !== "effects" || JSON.stringify(before) === JSON.stringify(after)) return after;
  const out = { ...after };
  delete out.group;
  return out;
}

/** Klippningen med övergången som Robin har valt. */
export const ownCut = (cut: Cut, transition: Transition): Cut => ({ ...unmarked(cut), transition });

/** Layouten som en mall sparar: utan nyckelbilder, som hör till klippets tider. */
export function layoutToSave(layout: Layout): Layout {
  const out = { ...layout };
  delete out.keyframes;
  return out;
}

const effectWords = (recipe: Recipe) => (captionTrack(recipe)?.words ?? []).filter((w) => w.style?.fx);
const effectCuts = (recipe: Recipe) => (recipe.cuts ?? []).filter((c) => c.fx);

/** Tiderna i ordning, utan dem som ligger tätt efter en annan. */
const apart = (times: number[]) =>
  [...times].sort((a, b) => a - b).reduce<number[]>((out, t) => (out.length && t - out[out.length - 1] < SAME_S ? out : [...out, t]), []);

/** Hur många effekter som ligger i klippet. Det som börjar samtidigt, som ett ord och dess ljud, är en effekt. */
export const effectCount = (recipe: Recipe): number =>
  apart([
    ...effectTracks(recipe).map((tr) => tr.start),
    ...effectTexts(recipe).map((tr) => tr.start ?? 0),
    ...movements(recipe.layout?.keyframes ?? []).map(([first]) => first.t),
    ...effectWords(recipe).map((w) => w.start),
    ...effectCuts(recipe).map((c) => c.end),
  ]).length;

export const hasEffects = (recipe: Recipe) => effectCount(recipe) > 0;

/** Nivån på effekterna i klippet. null: inga effekter. Effekter från före nivåerna är moments. */
export const levelOf = (recipe: Recipe): EffectsLevel | null => (hasEffects(recipe) ? (recipe.effects_level ?? "moments") : null);

/** Någon inzoomning är Robins egen, bredvid effekterna: Remove the effects lämnar den. */
export const hasOwnZoom = (recipe: Recipe) => hasEffects(recipe) && !!recipe.layout?.keyframes?.some((k) => !isEffectKey(k) && (k.zoom ?? 1) > 1);

function moveZooms(recipe: Recipe, d: number): Recipe["layout"] {
  const all = recipe.layout?.keyframes ?? [];
  const groups = movements(all);
  if (!groups.length) return recipe.layout;
  const stay = new Set(groups.filter(([first]) => first.t >= d).flat());
  const keyframes = all.flatMap((k) => (stay.has(k) ? [{ ...k, t: k.t - d }] : isEffectKey(k) ? [] : [k]));
  return { ...recipe.layout, keyframes: keyframes.sort((a, b) => a.t - b.t) };
}

/** Effekterna när in-punkten flyttas d sekunder, så att de ligger kvar i källan. Servern nekar tider under 0: ett ljud
 * eller en text som hamnar före början tas bort, och en rörelse tas bort hel. Texterna, orden och klippningarna flyttas av
 * moveIn. Egna ljud och nyckelbilder rörs inte. */
export function moveEffects(recipe: Recipe, d: number): Recipe {
  const sounds = new Set<unknown>(effectTracks(recipe));
  const gone = new Set<unknown>([...effectTracks(recipe), ...effectTexts(recipe)].filter((tr) => (tr.start ?? 0) < d));
  const tracks = recipe.tracks.filter((tr) => !gone.has(tr)).map((tr) => (sounds.has(tr) ? { ...(tr as SfxTrack), start: (tr as SfxTrack).start - d } : tr));
  return { ...recipe, layout: moveZooms(recipe, d), tracks };
}

const fileOf = (tr: SfxTrack) => tr.src.split("/").at(-1) ?? "";
const hitsOf = (recipe: Recipe) => effectTracks(recipe).filter((tr) => fileOf(tr).startsWith("small-"));
const keptWords = (recipe: Recipe) => (captionTrack(recipe)?.words ?? []).filter((w) => !isCut(w, recipe.cuts));

type Pieces = [number, number][];

/** Bitarna efter en cold open. */
const mainPieces = (recipe: Recipe): Pieces => keptPieces(recipe).slice(recipe.cold_open ? 1 : 0);

/** Minst halva ordet hörs, räknat på bitarna som servern gör. */
const halfHeard = (w: RecipeWord, main: Pieces) =>
  main.reduce((sum, [a, b]) => sum + Math.max(0, Math.min(w.end, b) - Math.max(w.start, a)), 0) >= (w.end - w.start) / 2 - 0.002;

/** Effekten ligger i en bortklippt del. Smällen ligger där ordet börjar, och den tiden får vara bortklippt när resten av
 * ordet hörs. */
function isLost(recipe: Recipe, main: Pieces, start: number): boolean {
  if (main.some(([a, b]) => start >= a - EDGE_S && start < b - END_S)) return false;
  return !(captionTrack(recipe)?.words ?? []).some((w) => Math.abs(w.start - start) < 0.002 && halfHeard(w, main));
}

/** Risern slutar efter att en smäll har börjat, på grund av en klippning mellan dem. Utan klippning har Robin dragit
 * ljudet. */
function lateRiser(recipe: Recipe, riser: SfxTrack): boolean {
  const pieces = keptPieces(recipe);
  const out = (t: number) => relToOutput(pieces, t, !!recipe.cold_open);
  const latest = (RISERS[fileOf(riser)] ?? 0) - OFF_S;
  return hitsOf(recipe)
    .filter((hit) => hit.start > riser.start)
    .some((hit) => {
      const gap = out(hit.start) - out(riser.start);
      return gap < latest && hit.start - riser.start - gap > EDGE_S;
    });
}

/** Effekternas zoom är olika på två sidor av en skarv. */
function zoomJumps(recipe: Recipe, main: Pieces): boolean {
  const keys = zoomKeys(recipe);
  const zoom = (t: number) => valueAt(keys, { zoom: 1 }, t).zoom;
  return main.slice(1).some(([start], i) => Math.abs(zoom(start) - zoom(main[i][1])) > JUMP);
}

const hasHeadline = (recipe: Recipe) => recipe.tracks.some((tr) => tr.type === "text" && tr.role === "headline");

/** Bandet där undertexten kan stå, som _caption_box i campaign/effekttakt.py: 0,35 är ordet som kan bli större. */
function onCaptions(recipe: Recipe, top: number, bottom: number): boolean {
  const cap = captionTrack(recipe);
  if (!cap?.enabled) return false;
  const half = (cap.style.size * (cap.max_lines + 0.35)) / 2;
  const ys = cap.keyframes?.length ? cap.keyframes.map((k) => k.y ?? cap.position.y) : [cap.position.y];
  return top < Math.max(...ys) + half && bottom > Math.min(...ys) - half;
}

/** Ett ord som poppar upp står på rubriken, i split på undertexten, eller utanför klippets bild, efter ett byte av läge. Som _taken i
 * campaign/effekttakt.py. I split står den högsta rubrikrutan på 0,4458-0,5542. */
function textMisplaced(recipe: Recipe, { transform, style }: TextTrack): boolean {
  const [layout, title] = [recipe.layout, hasHeadline(recipe)];
  const [y, half] = [transform?.y ?? 0.5, (style?.size ?? 0) * 0.4 - 0.001]; // 0,4 som i _box, och lite för avrundningen
  if (layout.mode === "split") return y + half > (title ? 0.4458 : 0.5) || onCaptions(recipe, y - half, y + half);
  return y - half < Math.max(title ? 0.27 : 0, layout.mode === "stacked" ? layout.split : 0);
}

/** Klippningar som Robin har gjort efteråt, eller ett byte av läge, har flyttat effekterna. Ett nyss uppdaterat recept ger aldrig true.
 * En stor smäll eller riser räcker. Av de små krävs SMALL_LOST, för en struken eller två märks inte bland trettio.
 * Zoomen jämförs bara på nivån moments: på full rör sig bilden med flit över klippningarna.
 * shortcut: ett ord som läggs tillbaka mellan risern och smällen ser ut som ett ljud Robin har dragit, så det ger false;
 * det kräver ett eget fält i receptet. */
export function effectsMoved(recipe: Recipe): boolean {
  if (!hasEffects(recipe)) return false;
  const main = mainPieces(recipe);
  const lost = (tr: { start?: number }) => isLost(recipe, main, tr.start ?? 0);
  const isBig = (tr: SfxTrack) => /^(riser|small)-/.test(fileOf(tr));
  const sounds = effectTracks(recipe);
  const big = sounds.filter(isBig);
  if (big.some(lost) || big.some((tr) => lateRiser(recipe, tr))) return true;
  if (recipe.effects_level !== "full" && zoomJumps(recipe, main)) return true;
  if (effectTexts(recipe).some((tr) => textMisplaced(recipe, tr))) return true;
  const small = [...sounds.filter((tr) => !isBig(tr)), ...effectTexts(recipe)].filter(lost);
  return apart(small.map((tr) => tr.start ?? 0)).length >= SMALL_LOST;
}

/** Frasen är slut efter ordet: meningen tar slut, eller ett komma som inte hör till ett utrop ("Oh, my God!"). */
const endsPhrase = (word: RecipeWord, first: boolean) => /[.!?]$/.test(word.text) || (/[,;:]$/.test(word.text) && (!first || /\d/.test(word.text)));

/** Orden från och med det som börjar närmast t. */
function wordsFrom(recipe: Recipe, t: number): RecipeWord[] {
  const words = keptWords(recipe);
  let first = 0;
  for (const [i, w] of words.entries()) if (Math.abs(w.start - t) < Math.abs(words[first].start - t)) first = i;
  return words.slice(first);
}

/** Orden från det som börjar närmast t: högst fyra, till frasens slut eller en paus. */
function wordsAt(recipe: Recipe, t: number): string {
  const [first, ...rest] = wordsFrom(recipe, t);
  if (!first || Math.abs(first.start - t) > NEAR_S) return "";
  const out = [first];
  for (const w of rest.slice(0, WORDS_MAX - 1)) {
    const last = out[out.length - 1];
    if (endsPhrase(last, out.length === 1) || w.start - last.end > GAP_S) break;
    out.push(w);
  }
  return out.map((w) => w.text).join(" ").replace(/[,;:]$/, "");
}

/** Ögonblicket för en zoom: där den är framme. Börjar den i en skarv är den framme efter ordet, och då gäller det
 * första ordet i biten (_keyframes i campaign/effekter.py). */
function zoomMoment(recipe: Recipe, begin: number, peak: number): number {
  if (!keptPieces(recipe).some(([a]) => Math.abs(a - begin) < 0.002)) return peak;
  const word = keptWords(recipe).find((w) => w.end > begin);
  return word && word.start < peak ? Math.max(word.start, begin) : peak;
}

/** Ögonblicken som ligger i receptet, i tidsordning: ett per smäll (small-*.wav). Utan ljud (kampanjen förbjuder
 * musik) de största zoomarna, där bilden är inzoomad. t från source.in. */
export function effectMoments(recipe: Recipe): { id: string; t: number; text: string }[] {
  const hits = hitsOf(recipe).map((tr) => ({ id: tr.id, t: tr.start }));
  const zooms = zoomKeys(recipe).flatMap((k, i, all) =>
    (k.zoom ?? 1) > 1 && (all[i - 1]?.zoom ?? 1) === 1 ? [{ id: `zoom-${k.t}`, t: zoomMoment(recipe, all[i - 1]?.t ?? k.t, k.t), zoom: k.zoom! }] : []
  );
  const top = zooms.sort((a, b) => b.zoom - a.zoom).slice(0, MOMENTS_MAX);
  return (hits.length ? hits : top).sort((a, b) => a.t - b.t).map(({ id, t }) => ({ id, t, text: wordsAt(recipe, t) }));
}

/** Innehållet utan versionen: en autosparning under anropet ändrar bara versionen. */
export const content = (recipe: Recipe) => JSON.stringify({ ...recipe, version: 0, rendered_version: null });

/** Serverns svar som nästa steg i historiken. "changed": receptet ändrades under anropet och svaret ska kastas.
 * "same": svaret är samma recept, så det blir inget steg. */
export function effectStep(sent: Recipe, now: Recipe, answer: Recipe): Recipe | "changed" | "same" {
  if (content(now) !== content(sent)) return "changed";
  if (content(answer) === content(sent)) return "same";
  return { ...answer, version: now.version, rendered_version: now.rendered_version };
}
