// Rena hjälpfunktioner för editorn. Tider är sekunder, positioner andelar 0-1, som i receptet.
import { captionTrack, ease, setKeyframe, valueAt, type BackgroundFile, type Box, type CaptionTrack, type Layout, type MediaTrack, type Cut, type Keyframe, type LayoutKeyframe, type Recipe, type RecipeWord, type TextTrack, type Track } from "../../lib/recipe";

type Span = { start: number; end: number };
type Piece = readonly [number, number];

/** Ett ord räknas som struket när mer än halva ordet ligger i cuts (samma regel som servern). */
export function isCut(word: Span, cuts: Span[]): boolean {
  const len = word.end - word.start;
  const inside = cuts.reduce((sum, c) => sum + Math.max(0, Math.min(word.end, c.end) - Math.max(word.start, c.start)), 0);
  return len <= 0 ? cuts.some((c) => c.start <= word.start && word.start < c.end) : inside > len / 2;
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

/** Flytta in-punkten. Tider i receptet räknas från source.in, så cuts, cold_open, ord, textlager och montaget flyttas lika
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
    // Montaget (mute, bitarna i group montage och musiken) ligger kvar efter poängen.
    ...(recipe.mute && { mute: recipe.mute.filter(([, b]) => b - d > 0).map(([a, b]) => [Math.max(0, a - d), b - d] as [number, number]) }),
    tracks: recipe.tracks.map((tr) => {
      if (tr.type === "captions") return { ...tr, words: tr.words.map((w: RecipeWord) => shift(w)) };
      if (tr.type === "music" || (tr.type === "media" && tr.group === "montage"))
        return { ...tr, start: tr.start - d, end: tr.end == null ? tr.end : tr.end - d };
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

/** Rutan ur källan (andelar) beskuren till målets form (bredd/höjd i pixlar), med samma mitt. Som object-fit: cover. */
export function coverRect(rect: Box, srcW: number, srcH: number, aspect: number): [number, number, number, number] {
  const [x, y, w, h] = [rect[0] * srcW, rect[1] * srcH, rect[2] * srcW, rect[3] * srcH];
  if (w / h > aspect) {
    const nw = h * aspect;
    return [x + (w - nw) / 2, y, nw, h];
  }
  const nh = w / aspect;
  return [x, y + (h - nh) / 2, w, nh];
}

export const TEXT_TRANSFORM = { x: 0.5, y: 0.3, scale: 1, rotate: 0 };
export const TEXT_STYLE = { font: "Montserrat", size: 0.05, color: "#FFFFFF", stroke: "#000000" };

/** Receptet med spåret id ändrat av fn. */
export function updateTrack<T extends Track>(recipe: Recipe, id: string, fn: (track: T) => T): Recipe {
  return { ...recipe, tracks: recipe.tracks.map((tr) => (tr.id === id ? fn(tr as T) : tr)) };
}

/** Var spåret står (mitten, andelar) och hur stort det är: undertextens storlek eller textlagrets skala. */
export function placeOf(track: Track): { x: number; y: number; scale: number } | null {
  if (track.type === "captions") return { ...track.position, scale: track.style.size };
  if (track.type === "text" && !track.role) {
    const tf = track.transform ?? TEXT_TRANSFORM;
    return { x: tf.x, y: tf.y, scale: tf.scale };
  }
  if (track.type === "media") return { x: track.transform.x, y: track.transform.y, scale: track.transform.scale };
  return null;
}

/** Flytta eller skala undertexten, ett fritt textlager eller media. Undertextens storlek 0,02-0,15, textens skala 0,3-4, mediets 0,05-4. */
export function place(recipe: Recipe, id: string, next: { x?: number; y?: number; scale?: number }): Recipe {
  return updateTrack<Track>(recipe, id, (tr) => {
    if (tr.type === "captions") {
      return {
        ...tr,
        position: { x: clamp(next.x ?? tr.position.x, 0, 1), y: clamp(next.y ?? tr.position.y, 0, 1) },
        style: { ...tr.style, size: clamp(next.scale ?? tr.style.size, 0.02, 0.15) },
      };
    }
    if (tr.type === "text" && !tr.role) {
      const tf = tr.transform ?? TEXT_TRANSFORM;
      return {
        ...tr,
        transform: {
          ...tf,
          x: clamp(next.x ?? tf.x, 0, 1),
          y: clamp(next.y ?? tf.y, 0, 1),
          scale: clamp(next.scale ?? tf.scale, 0.3, 4),
        },
      };
    }
    if (tr.type === "media") {
      const tf = tr.transform;
      return { ...tr, transform: { ...tf, x: clamp(next.x ?? tf.x, 0, 1), y: clamp(next.y ?? tf.y, 0, 1), scale: clamp(next.scale ?? tf.scale, 0.05, 4) } };
    }
    return tr;
  });
}

/** Rutan (andelar) med formen aspect (bredd/höjd i pixlar), samma mitt, inom bilden. Som CampaignFacecam:s fit. */
export function fitBox(box: Box, aspect: number, srcW: number, srcH: number): Box {
  const [x, y, w, h] = box;
  const cx = (x + w / 2) * srcW;
  const cy = (y + h / 2) * srcH;
  const pw = clamp(w * srcW, 50, Math.min(srcW, srcH * aspect));
  const ph = pw / aspect;
  const px = clamp(cx - pw / 2, 0, srcW - pw);
  const py = clamp(cy - ph / 2, 0, srcH - ph);
  return [px / srcW, py / srcH, pw / srcW, ph / srcH];
}

/** Panelens form i pixlar i 9:16 (1080 x 1920): kameran överst (split) och spelet under. */
export const panelAspect = (kind: "webcam" | "game", split: number) => 1080 / (1920 * (kind === "webcam" ? split : 1 - split));

// --- Version 2: lager på tidslinjen, ljud, face, zoom och textanimationer ---

/** Dra ett lager på tidslinjen d sekunder: hela lagret, starten eller slutet. Inom 0..duration, minst min långt. */
export function moveSpan(span: Span, op: "move" | "start" | "end", d: number, duration: number, min = 0.1): Span {
  const round = (t: number) => Math.round(t * 1000) / 1000;
  if (op === "move") {
    const len = span.end - span.start;
    const start = clamp(span.start + d, 0, Math.max(0, duration - len));
    return { start: round(start), end: round(start + len) };
  }
  if (op === "start") return { start: round(clamp(span.start + d, 0, span.end - min)), end: span.end };
  return { start: span.start, end: round(clamp(span.end + d, span.start + min, duration)) };
}

/** Tiden på det färdiga klippet för tiden rel i receptet. I ett cut: där nästa bit börjar. cold: första biten är cold open. */
export function relToOutput(pieces: Piece[], rel: number, cold: boolean): number {
  const first = cold && pieces.length > 1 ? 1 : 0;
  let i = pieces.findIndex(([a, b], k) => k >= first && a <= rel && rel < b);
  if (i < 0) i = pieces.findIndex(([a], k) => k >= first && a > rel);
  if (i < 0) return pieces.reduce((sum, [a, b]) => sum + b - a, 0);
  return outputAt(pieces, i, rel);
}

const DUCK = 10 ** (-18 / 20);
const SPEECH_GAP_S = 0.35;

/** Musikens ducking: -18 dB när ett ord sägs, och i taluppehåll under 0,35 s. shortcut: ingen mjuk övergång på 0,1 s i förhandsvisningen. */
export function duckGain(words: Span[], t: number): number {
  for (const [i, w] of words.entries()) {
    const next = words[i + 1];
    const end = next && next.start - w.end < SPEECH_GAP_S ? next.start : w.end;
    if (w.start <= t && t < end) return DUCK;
  }
  return 1;
}

/** Ansiktets mitt (andel av källans bredd) vid källans tid t, linjärt mellan punkterna. null utan punkter. */
export function faceXAt(points: { t: number; x: number }[], t: number): number | null {
  if (!points.length) return null;
  const i = points.findIndex((p) => p.t > t);
  if (i === 0) return points[0].x;
  if (i < 0) return points.at(-1)!.x;
  const [a, b] = [points[i - 1], points[i]];
  return a.x + ((b.x - a.x) * (t - a.t)) / (b.t - a.t);
}

/** Zoom 1-4 med mitten flyttad så att det som visas ligger inom bilden. */
export function zoomView(v: { zoom: number; x: number; y: number }): { zoom: number; x: number; y: number } {
  const zoom = clamp(v.zoom, 1, 4);
  const half = 0.5 / zoom;
  return { zoom, x: clamp(v.x, half, 1 - half), y: clamp(v.y, half, 1 - half) };
}

type Anim = { in: string; out: string; duration: number };
const SLIDE = 0.05; // som recipe_ass.SLIDE: så långt texten glider, andel av höjden

/** Som recipe_ass._animate: u går från 0 (osynlig) till 1 (som utan animation). */
function animate(state: { opacity: number; scale: number; dy: number; chars: number }, kind: string, u: number) {
  if (kind === "fade") state.opacity *= u;
  if (kind === "pop") state.scale *= ease("out", u);
  if (kind === "slide-up" || kind === "slide-down") {
    state.dy += SLIDE * (1 - ease("out", u));
    state.opacity *= u;
  }
}

/** Textens in- och utanimation som servern ritar den: opacity, skala, förflyttning (andel av höjden) och andel tecken.
 * start och end är lagrets tider på det färdiga klippet. duration är högst halva lagrets längd. */
export function textAnim(anim: Anim | undefined, rel: number, start: number, end: number) {
  const state = { opacity: 1, scale: 1, dy: 0, chars: 1 };
  const d = anim ? Math.min(anim.duration, (end - start) / 2) : 0;
  if (!anim || d <= 0) return state;
  const u = clamp((rel - start) / d, 0, 1); // 0 vid start, 1 när inanimationen är klar
  const v = clamp((end - rel) / d, 0, 1); // 1 tills utanimationen börjar, 0 vid slutet
  if (anim.in === "typewriter") state.chars = u;
  else animate(state, anim.in, u);
  animate(state, anim.out, v);
  return state;
}

/** Mediaspåren som syns vid rel. end null: till klippets slut, som i Python. */
export const mediaAt = (tracks: Track[], rel: number, duration: number) =>
  tracks.filter((tr): tr is MediaTrack => tr.type === "media" && tr.start <= rel && rel < (tr.end ?? duration));

const round3 = (t: number) => Math.round(t * 1000) / 1000;

/** Nyckelbilderna för ett spår som kan ha dem (undertext, fri text, media). */
export function keyframesOf(track: Track | undefined): Keyframe[] | undefined {
  if (!track) return undefined;
  if (track.type === "captions" || track.type === "media" || (track.type === "text" && !track.role)) return track.keyframes;
  return undefined;
}

/** Spåret med nya nyckelbilder. */
export function withKeyframes(recipe: Recipe, id: string, keyframes: Keyframe[]): Recipe {
  return updateTrack<Track>(recipe, id, (tr) => ({ ...tr, keyframes }) as Track);
}

/** Som place, men har spåret nyckelbilder ändras nyckelbilden vid rel (eller en ny läggs till där).
 * Undertextens storlek ändras alltid i stilen, eftersom dess nyckelbilders scale är en faktor. */
export function placeAt(recipe: Recipe, id: string, next: { x?: number; y?: number; scale?: number }, rel: number): Recipe {
  const track = recipe.tracks.find((tr) => tr.id === id);
  const list = keyframesOf(track);
  const at = track && placeOf(track);
  if (!list?.length || !at) return place(recipe, id, next);
  const old = list.find((k) => Math.abs(k.t - rel) < 1e-3) ?? { t: round3(rel) };
  const now = valueAt(list, { x: at.x, y: at.y }, rel);
  const kf: Keyframe = { ...old, x: clamp(next.x ?? now.x, 0, 1), y: clamp(next.y ?? now.y, 0, 1) };
  const caption = track.type === "captions";
  if (next.scale !== undefined && !caption) kf.scale = clamp(next.scale, track.type === "media" ? 0.05 : 0.3, 4);
  const keyed = withKeyframes(recipe, id, setKeyframe(list, kf));
  return caption && next.scale !== undefined ? place(keyed, id, { scale: next.scale }) : keyed;
}

// --- Läget split: klippet i 420-960 av 1920, bakgrundsvideon i 960-1920 ---

const SEAM_Y = 0.5;
const SPLIT_CAPTION_Y = 0.44;

/** Den förvalda rutan i split: 75 % av bredden i mitten, 2:1, en fjärdedel ner i utrymmet. Som ffmpeg-raden i clipper.py. */
export function splitBox(srcW: number, srcH: number): Box {
  const h = (srcW * 3) / 8 / srcH;
  return [1 / 8, (1 - h) / 4, 3 / 4, h];
}

/** Spelrutans form (bredd/höjd i pixlar) i läget. */
export const gameAspect = (mode: Layout["mode"], split: number) =>
  mode === "split" ? 1080 / 540 : mode === "zoom" ? 1080 / 1920 : panelAspect("game", split);

/** Spelrutan när ingen är vald: splitBox i split, annars mitten av källan i lägets form. */
export const defaultGame = (mode: Layout["mode"], split: number, srcW: number, srcH: number): Box =>
  mode === "split" ? splitBox(srcW, srcH) : fitBox([0.2, 0, 0.6, 1], gameAspect(mode, split), srcW, srcH);

/** Undertextens förvalda höjd utanför split, som _caption_spot i campaign/recipe.py. */
function captionHome(layout: Layout, preset: string): number {
  if (layout.mode === "square") return 0.5;
  return layout.mode === "stacked" && preset === "box" ? round3(1 - layout.split) : 0.75;
}

/** Bilden på höjden y (andel av 9:16) i läget: källrutan i pixlar [x, y, w, h], och var bilden börjar och hur hög den är.
 * I split räknas zoomens y i klippets bild, inte i hela 9:16. Lägena som i drawLayout; face räknas som mitten. */
function pictureAt({ mode, split, webcam, game }: Layout, y: number, { width: srcW, height: srcH }: Recipe["source"]): { rect: [number, number, number, number]; top: number; height: number } {
  const cover = (box: Box | null, top: number, height: number, aspect = 1080 / (1920 * height)) => ({ rect: coverRect(box ?? [0, 0, 1, 1], srcW, srcH, aspect), top, height });
  if (mode === "split") return cover(game ?? splitBox(srcW, srcH), 0, 1, gameAspect(mode, split));
  if (mode === "square") return cover(null, 420 / 1920, 1080 / 1920);
  if (mode === "zoom") return cover(game, 0, 1);
  if (mode === "stacked" || mode === "webcam") return y < split ? cover(webcam, 0, split) : cover(game, split, 1 - split);
  const height = mode === "fit" ? (1080 * srcH) / srcW / 1920 : 1;
  return cover(null, (1 - height) / 2, height);
}

/** Zoomens nyckelbilder räknade om från receptets läge till läget next, så att de pekar på samma plats i källan. Utanför bilden: kanten. */
function moveZoom({ layout, source }: Recipe, next: Layout): LayoutKeyframe[] | undefined {
  return next.keyframes?.map((k) => {
    const [x, y] = [k.x ?? 0.5, k.y ?? 0.5];
    const from = pictureAt(layout, y, source);
    const to = pictureAt(next, 1, source); // y 1: spelrutan i stacked och webcam
    const px = from.rect[0] + x * from.rect[2];
    const py = from.rect[1] + ((y - from.top) / from.height) * from.rect[3];
    return { ...k, x: clamp((px - to.rect[0]) / to.rect[2], 0, 1), y: clamp(to.top + ((py - to.rect[1]) / to.rect[3]) * to.height, 0, 1) };
  });
}

/** Receptet med en ny layout. In i split: undertexten flyttas upp om den når skarven. Ut: tillbaka, om den står kvar där.
 * Ett färdigt 9:16-klipp (raw) är redan skuret, så det går inte in i eller ut ur split. En vald bakgrund tas aldrig bort. */
export function withLayout(recipe: Recipe, layout: Layout): Recipe {
  const old = recipe.layout;
  const crosses = (layout.mode === "split") !== (old.mode === "split");
  const stays = crosses && recipe.source.kind === "raw";
  if (stays) return { ...recipe, layout: { ...layout, mode: old.mode, background: old.background } };
  const next = { ...layout, background: layout.background ?? old.background };
  if (!crosses) return { ...recipe, layout: next };
  return moveCaptions({ ...recipe, layout: { ...next, keyframes: moveZoom(recipe, layout) } });
}

/** Undertexten till sin plats i det nya läget, efter ett byte in i eller ut ur split. */
function moveCaptions(recipe: Recipe): Recipe {
  const { layout } = recipe;
  const into = layout.mode === "split";
  const cap = captionTrack(recipe);
  if (!cap) return recipe;
  const half = (cap.max_lines * cap.style.size) / 2;
  const move = (y: number, scale = 1) => {
    if (into) return y + half * scale > SEAM_Y ? SPLIT_CAPTION_Y : y;
    return y === SPLIT_CAPTION_Y ? captionHome(layout, cap.preset) : y;
  };
  return updateTrack<CaptionTrack>(recipe, cap.id, (tr) => ({
    ...tr,
    position: { ...tr.position, y: move(tr.position.y) },
    ...(tr.keyframes && { keyframes: tr.keyframes.map((k) => (k.y === undefined ? k : { ...k, y: move(k.y, k.scale) })) }),
  }));
}

/** Byt läge. split delar game med de andra lägena men har en annan form: in och ut ger den förvalda rutan i det nya läget.
 * null i split är den förvalda. Ut ur split skrivs rutan ut, för servern drar ut bilden när stacked saknar ruta. */
export function withMode(recipe: Recipe, mode: Layout["mode"]): Recipe {
  const { layout, source } = recipe;
  const leaves = layout.mode === "split" && mode !== "split";
  const game = mode === "split" ? null : leaves ? defaultGame(mode, layout.split, source.width, source.height) : layout.game;
  return withLayout(recipe, { ...layout, mode, game });
}

/** Bakgrundens tid vid klippets färdiga tid t: den börjar om när den tar slut. */
export const loopTime = (t: number, duration: number) => (duration > 0 ? t % duration : 0);

/** Hur långt isär två tider i en loop är. Över varvet räknas den korta vägen, så att videon inte hoppar där. */
export function loopDrift(a: number, b: number, duration: number): number {
  const d = Math.abs(a - b);
  return Math.min(d, Math.abs(duration - d));
}

/** Den valda bakgrunden, eller den första när ingen är vald eller filen är borta. Som servern. */
export const chosenBackground = (files: BackgroundFile[], name: string | null | undefined): BackgroundFile | undefined =>
  files.find((f) => f.file === name) ?? files[0];
