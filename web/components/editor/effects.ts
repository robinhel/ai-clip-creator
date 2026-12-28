// Rena funktioner för fliken Effects. Relativa importer, så att vitest kan köra dem utan alias.
import { captionTrack, isCut, type Layout, type LayoutKeyframe, type Recipe, type SfxTrack } from "../../lib/recipe";

const NEAR_S = 1; // längre från närmaste ord än så: smällen hör inte till några ord
const GAP_S = 0.5;
const WORDS_MAX = 4;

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

/** Orden från det som börjar närmast t: högst fyra, till meningens slut eller en paus. */
function wordsAt(recipe: Recipe, t: number): string {
  const words = (captionTrack(recipe)?.words ?? []).filter((w) => !isCut(w, recipe.cuts));
  let first = -1;
  for (const [i, w] of words.entries()) if (first < 0 || Math.abs(w.start - t) < Math.abs(words[first].start - t)) first = i;
  if (first < 0 || Math.abs(words[first].start - t) > NEAR_S) return "";
  const out = [words[first]];
  for (const w of words.slice(first + 1, first + WORDS_MAX)) {
    const last = out[out.length - 1];
    if (/[.!?]$/.test(last.text) || w.start - last.end > GAP_S) break;
    out.push(w);
  }
  return out.map((w) => w.text).join(" ");
}

/** Ögonblicken som ligger i receptet, i tidsordning: ett per smäll (small-*.wav). Utan ljud (kampanjen förbjuder
 * musik) ett per zoom, där bilden är inzoomad. t från source.in. */
export function effectMoments(recipe: Recipe): { id: string; t: number; text: string }[] {
  const hits = effectTracks(recipe)
    .filter((tr) => tr.src.split("/").at(-1)?.startsWith("small-"))
    .map((tr) => ({ id: tr.id, t: tr.start }));
  const zooms = zoomKeys(recipe)
    .filter((k, i, all) => (k.zoom ?? 1) > 1 && (all[i - 1]?.zoom ?? 1) === 1)
    .map((k) => ({ id: `zoom-${k.t}`, t: k.t }));
  return (hits.length ? hits : zooms).sort((a, b) => a.t - b.t).map((m) => ({ ...m, text: wordsAt(recipe, m.t) }));
}

/** Innehållet utan versionen: en autosparning under anropet ändrar bara versionen. */
const content = (recipe: Recipe) => JSON.stringify({ ...recipe, version: 0, rendered_version: null });

/** Serverns svar som nästa steg i historiken. "changed": receptet ändrades under anropet och svaret ska kastas.
 * "same": svaret är samma recept, så det blir inget steg. */
export function effectStep(sent: Recipe, now: Recipe, answer: Recipe): Recipe | "changed" | "same" {
  if (content(now) !== content(sent)) return "changed";
  if (content(answer) === content(sent)) return "same";
  return { ...answer, version: now.version, rendered_version: now.rendered_version };
}
