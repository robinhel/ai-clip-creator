// Rena funktioner för fliken Effects. Relativa importer, så att vitest kan köra dem utan alias.
import { captionTrack, isCut, type Recipe, type SfxTrack } from "../../lib/recipe";

const NEAR_S = 1; // längre från närmaste ord än så: smällen hör inte till några ord
const GAP_S = 0.5;
const WORDS_MAX = 4;

const effectTracks = (recipe: Recipe) => recipe.tracks.filter((tr): tr is SfxTrack => tr.type === "sfx" && tr.group === "effects");

/** Effekternas egna nyckelbilder. Samma märke som MARK_X i campaign/effekter.py. */
const zoomKeys = (recipe: Recipe) => (recipe.layout.keyframes ?? []).filter((k) => k.x === 0.500001 && k.ease === "in-out");

export const hasEffects = (recipe: Recipe) => effectTracks(recipe).length > 0 || zoomKeys(recipe).length > 0;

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
