// Byt läge i ett recept: undertexten, zoomen och spelrutan följer med in i och ut ur split. Samma regler som campaign/delad.py.
import { captionTrack, type Box, type CaptionTrack, type Layout, type LayoutKeyframe, type Preset, type Recipe } from "../../lib/recipe";
import { cameraBox, clamp, coverRect, defaultGame, gameAspect, round3, updateTrack } from "./editorMath";
import { isEffectKey } from "./effects";
import { SEAM_Y, seamSpan } from "./seam";

const SPLIT_CAPTION_Y = 0.395;

/** Undertextens förvalda mallar och höjder i läget, som _caption_spot i campaign/recipe.py. Den första gäller vid ett byte;
 * kampanjens val mellan box och vit-klassisk finns inte i receptet. */
export function captionHome({ mode, split }: Layout): [preset: string, y: number][] {
  if (mode === "split") return [["ett-ord", SPLIT_CAPTION_Y]];
  if (mode === "square") return [["ord-for-ord", 0.5]];
  return [["box", mode === "stacked" ? round3(1 - split) : 0.75], ["vit-klassisk", 0.75]];
}

/** Det en mall sätter på undertexten. */
export const presetLook = (p: Preset) => ({ preset: p.id, animation: p.animation, words_per_page: p.words_per_page, max_lines: p.max_lines, style: p.style });

/** Bilden på höjden y (andel av 9:16) i läget: källrutan i pixlar [x, y, w, h], och var bilden börjar och hur hög den är.
 * I split räknas zoomens y i klippets bild, inte i hela 9:16. Lägena som i drawLayout; face räknas som mitten. */
function pictureAt({ mode, split, webcam, game }: Layout, y: number, { width: srcW, height: srcH }: Recipe["source"]): { rect: [number, number, number, number]; top: number; height: number } {
  const cover = (box: Box | null, top: number, height: number, aspect = 1080 / (1920 * height)) => ({ rect: coverRect(box ?? [0, 0, 1, 1], srcW, srcH, aspect), top, height });
  if (mode === "split") return cover(game, 0, 1, gameAspect(mode, split));
  if (mode === "square") return cover(null, 420 / 1920, 1080 / 1920);
  if (mode === "zoom") return cover(game, 0, 1);
  if (mode === "webcam") return cover(webcam, 0, 1);
  if (mode === "stacked") return y < split ? cover(webcam, 0, split) : cover(game, split, 1 - split);
  const height = mode === "fit" ? (1080 * srcH) / srcW / 1920 : 1;
  return cover(null, (1 - height) / 2, height);
}

/** Punkten som står still när effekterna zoomar, som _spot i campaign/effekter.py. */
const effectAnchor = ({ mode, split }: Layout) => (mode === "stacked" ? split : mode === "square" ? 420 / 1920 : mode === "zoom" ? 416 / 1920 : 0.5);

/** Zoomens nyckelbilder räknade om från receptets läge till läget next, så att de pekar på samma plats i källan. Utanför bilden: kanten.
 * Effekternas behåller x, där det äldre märket sitter, och får det nya lägets fasta punkt. */
function moveZoom({ layout, source }: Recipe, next: Layout): LayoutKeyframe[] | undefined {
  const anchor = effectAnchor(next);
  return next.keyframes?.map((k) => {
    if (isEffectKey(k)) return { ...k, y: Math.round((anchor + (0.5 - anchor) / (k.zoom ?? 1)) * 1e6) / 1e6 };
    const [x, y] = [k.x ?? 0.5, k.y ?? 0.5];
    const from = pictureAt(layout, y, source);
    const to = pictureAt(next, 1, source); // y 1: spelrutan i stacked
    const px = from.rect[0] + x * from.rect[2];
    const py = from.rect[1] + ((y - from.top) / from.height) * from.rect[3];
    return { ...k, x: clamp((px - to.rect[0]) / to.rect[2], 0, 1), y: clamp(to.top + ((py - to.rect[1]) / to.rect[3]) * to.height, 0, 1) };
  });
}

/** Det bytet av läge behöver utöver receptet: serverns mallar, och rubriken som syns ("" när ingen ritas). */
export type LayoutContext = { presets: Preset[]; hook: string };

/** Receptet med en ny layout. In i eller ut ur split byter undertexten till det nya lägets förval (moveCaptions).
 * Ett färdigt 9:16-klipp (raw) är redan skuret, så det går inte in i eller ut ur split. En vald bakgrund tas aldrig bort. */
export function withLayout(recipe: Recipe, layout: Layout, context: LayoutContext): Recipe {
  const old = recipe.layout;
  const crosses = (layout.mode === "split") !== (old.mode === "split");
  const stays = crosses && recipe.source.kind === "raw";
  if (stays) return { ...recipe, layout: { ...layout, mode: old.mode, background: old.background } };
  const next = { ...layout, background: layout.background ?? old.background };
  if (!crosses) return { ...recipe, layout: next };
  return moveCaptions({ ...recipe, layout: { ...next, keyframes: moveZoom(recipe, layout) } }, old, context);
}

/** Varje värde i part finns likadant i whole. */
const sameValues = <T extends object>(part: T, whole: T) => (Object.keys(part) as (keyof T)[]).every((key) => part[key] === whole[key]);

/** Undertexten står orörd i ett av förvalen för läget: mallens stil på mallens plats, utan nyckelbilder. */
function isHome(cap: CaptionTrack, layout: Layout, presets: Preset[]): boolean {
  if (cap.keyframes?.length || cap.position.x !== 0.5) return false;
  return captionHome(layout).some(([id, y]) => {
    const preset = presets.find((p) => p.id === id);
    if (!preset || cap.position.y !== y) return false;
    const { style, ...look } = presetLook(preset);
    return sameValues(look, cap) && sameValues(style, cap.style);
  });
}

/** Höjden för ett block vars halva höjd är half: kvar om det går fritt från rubriken och skarven, annars upp ovanför. */
function clearOfSeam(y: number, half: number, hook: string): number {
  const [top, bottom] = seamSpan(hook) ?? [SEAM_Y, SEAM_Y];
  if (y + half <= top || y - half >= bottom) return y;
  return Math.min(SPLIT_CAPTION_Y, Math.floor((top - half) * 1000) / 1000);
}

/** Undertexten efter ett byte in i eller ut ur split. Står den i förvalet för det gamla läget får den det nya lägets.
 * Annars är den Robins egen: stilen behålls, och i split flyttas bara höjden om blocket krockar med rubriken eller skarven. */
function moveCaptions(recipe: Recipe, old: Layout, { presets, hook }: LayoutContext): Recipe {
  const cap = captionTrack(recipe);
  if (!cap) return recipe;
  const [id, homeY] = captionHome(recipe.layout)[0];
  const preset = presets.find((p) => p.id === id);
  if (preset && isHome(cap, old, presets)) return updateTrack<CaptionTrack>(recipe, cap.id, (tr) => ({ ...tr, ...presetLook(preset), position: { x: 0.5, y: homeY } }));
  if (recipe.layout.mode !== "split") return recipe;
  const half = (cap.max_lines * cap.style.size) / 2;
  const position = { ...cap.position, y: clearOfSeam(cap.position.y, half, hook) };
  const keyframes = cap.keyframes?.map((k) => (k.y === undefined ? k : { ...k, y: clearOfSeam(k.y, half * (k.scale ?? 1), hook) }));
  return updateTrack<CaptionTrack>(recipe, cap.id, (tr) => ({ ...tr, position, ...(keyframes && { keyframes }) }));
}

/** Mallens layout på klippet. Klippets nyckelbilder ligger kvar. I split hör rutan (ansiktet) och bakgrunden till klippet, som i campaign/edit_templates.py:
 * har klippet inga egna är de null tills servern har svarat. */
export function templateLayout({ layout: own }: Recipe, layout: Layout): Layout {
  const next = { ...own, ...layout };
  if (layout.mode !== "split") return next;
  return { ...next, game: own.mode === "split" ? own.game : null, background: own.background };
}

/** Byt läge. split delar game med de andra lägena men har en annan form: in och ut ger den förvalda rutan i det nya läget.
 * null i split är den förvalda. Ut ur split skrivs rutan ut, för servern drar ut bilden när stacked saknar ruta. */
export function withMode(recipe: Recipe, mode: Layout["mode"], context: LayoutContext): Recipe {
  const { layout, source } = recipe;
  if (mode === layout.mode) return recipe;
  const leaves = layout.mode === "split" && mode !== "split";
  const game = mode === "split" ? null : leaves ? defaultGame(mode, layout.split, source.width, source.height) : layout.game;
  const webcam = layout.mode === "webcam" ? cameraBox(layout.webcam, layout.split, source.width, source.height) : layout.webcam;
  return withLayout(recipe, { ...layout, mode, game, webcam }, context);
}
