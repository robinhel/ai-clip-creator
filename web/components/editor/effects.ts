// Rena funktioner för fliken Effects. Relativa importer, så att vitest kan köra dem utan alias.
import { captionTrack, isCut, keptPieces, valueAt, type Layout, type LayoutKeyframe, type Recipe, type RecipeWord, type SfxTrack } from "../../lib/recipe";
import { relToOutput } from "./editorMath";

const NEAR_S = 1; // längre från närmaste ord än så: smällen hör inte till några ord
const GAP_S = 0.5;
const WORDS_MAX = 4;
const EDGE_S = 0.05; // bitarna börjar på hela bildrutor, så ett ljud kan ligga lite utanför sin bit
const OFF_S = 0.1; // så mycket får risern sluta efter att smällen har börjat
const JUMP = 0.01; // så mycket får zoomen skilja mellan två bitar

/** Risernas längd i sekunder, samma som RISERS i campaign/effektljud.py. */
const RISERS: Record<string, number> = { "riser-short.wav": 0.8, "riser-medium.wav": 1.2, "riser-long.wav": 1.8 };

const effectTracks = (recipe: Recipe) => recipe.tracks.filter((tr): tr is SfxTrack => tr.type === "sfx" && tr.group === "effects");

/** Riser och smäll ligger i appens egen mapp (FOLDER i campaign/effektljud.py). */
export const isEffectSound = (id: string) => id.startsWith("_effekter/");

const MARK_X = 0.500001; // märket på effekternas nyckelbilder, samma som i campaign/effekter.py

/** Effekternas egna nyckelbilder. */
const zoomKeys = (recipe: Recipe) => (recipe.layout?.keyframes ?? []).filter((k) => k.x === MARK_X && k.ease === "in-out");

/** Nyckelbilderna när Robin har ändrat någon av dem: hela zoomen blir hans egen. Annars kan Remove the effects ta bort
 * en del av den, och klippet blir kvar inzoomat. */
export const ownZoom = (keyframes: LayoutKeyframe[]) => keyframes.map((k) => (k.x === MARK_X ? { ...k, x: 0.5 } : k));

/** Layouten som en mall sparar: utan nyckelbilder, som hör till klippets tider. */
export function templateLayout(layout: Layout): Layout {
  const out = { ...layout };
  delete out.keyframes;
  return out;
}

/** Mallens layout på klippet. Klippets nyckelbilder ligger kvar. */
export const withTemplateLayout = (recipe: Recipe, layout: Layout): Recipe => ({ ...recipe, layout: { ...recipe.layout, ...layout } });

export const hasEffects = (recipe: Recipe) => effectTracks(recipe).length > 0 || zoomKeys(recipe).length > 0;

/** Zoomen in är Robins egen, men ljuden är effekternas: Remove the effects tar bara ljuden. */
export const hasOwnZoom = (recipe: Recipe) =>
  effectTracks(recipe).length > 0 && !zoomKeys(recipe).length && !!recipe.layout?.keyframes?.some((k) => (k.zoom ?? 1) > 1);

/** Zoomarna var för sig. En zoom börjar på nyckelbilden med zoom 1 som följs av inzoomningen. */
function zoomGroups(recipe: Recipe) {
  const groups: ReturnType<typeof zoomKeys>[] = [];
  zoomKeys(recipe).forEach((k, i, all) => {
    const starts = k.zoom === 1 && (all[i + 1]?.zoom ?? 1) > 1;
    if (starts || !groups.length) groups.push([]);
    groups[groups.length - 1].push(k);
  });
  return groups;
}

function moveZooms(recipe: Recipe, d: number): Recipe["layout"] {
  const groups = zoomGroups(recipe);
  if (!groups.length) return recipe.layout;
  const ours = new Set(groups.flat());
  const moved = groups.filter(([first]) => first.t >= d).flatMap((group) => group.map((k) => ({ ...k, t: k.t - d })));
  const own = (recipe.layout.keyframes ?? []).filter((k) => !ours.has(k));
  return { ...recipe.layout, keyframes: [...own, ...moved].sort((a, b) => a.t - b.t) };
}

/** Effekterna när in-punkten flyttas d sekunder, så att de ligger kvar i källan. Servern nekar tider under 0: ett ljud
 * som hamnar före början tas bort, och en zoom tas bort hel. Egna ljud och nyckelbilder rörs inte. */
export function moveEffects(recipe: Recipe, d: number): Recipe {
  const sounds = new Map<string, SfxTrack>(effectTracks(recipe).map((tr) => [tr.id, { ...tr, start: tr.start - d }]));
  const tracks = recipe.tracks.map((tr) => sounds.get(tr.id) ?? tr).filter((tr) => !sounds.has(tr.id) || sounds.get(tr.id)!.start >= 0);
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

/** Ljudet ligger i en bortklippt del. Smällen ligger där ordet börjar, och den tiden får vara bortklippt när resten av
 * ordet hörs. */
function lostSound(recipe: Recipe, main: Pieces, { start }: SfxTrack): boolean {
  if (main.some(([a, b]) => start >= a - EDGE_S && start <= b + EDGE_S)) return false;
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

/** Klippningar som Robin har gjort efteråt har flyttat effekterna. Ett nyss uppdaterat recept ger aldrig true.
 * shortcut: ett ord som läggs tillbaka mellan risern och smällen ser ut som ett ljud Robin har dragit, så det ger false;
 * det kräver ett eget fält i receptet. */
export function effectsMoved(recipe: Recipe): boolean {
  if (!hasEffects(recipe)) return false;
  const main = mainPieces(recipe);
  return zoomJumps(recipe, main) || effectTracks(recipe).some((tr) => lostSound(recipe, main, tr) || lateRiser(recipe, tr));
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
 * musik) ett per zoom, där bilden är inzoomad. t från source.in. */
export function effectMoments(recipe: Recipe): { id: string; t: number; text: string }[] {
  const hits = hitsOf(recipe).map((tr) => ({ id: tr.id, t: tr.start }));
  const zooms = zoomKeys(recipe).flatMap((k, i, all) =>
    (k.zoom ?? 1) > 1 && (all[i - 1]?.zoom ?? 1) === 1 ? [{ id: `zoom-${k.t}`, t: zoomMoment(recipe, all[i - 1]?.t ?? k.t, k.t) }] : []
  );
  return (hits.length ? hits : zooms).sort((a, b) => a.t - b.t).map((m) => ({ ...m, text: wordsAt(recipe, m.t) }));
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
