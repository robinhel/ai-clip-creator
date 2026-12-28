"use client";

import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties, type RefObject } from "react";
import { cn } from "@/lib/utils";
import { api, getFaceTrack, listBackgrounds, mediaUrl } from "@/lib/api";
import {
  captionTrack,
  clipDuration,
  keptPieces,
  outputWords,
  pages,
  pageTimes,
  SAFE_ZONES,
  valueAt,
  wordColor,
  type BackgroundFile,
  type CaptionTrack,
  type ImageTrack,
  type MediaTrack,
  type Recipe,
  type TextTrack,
} from "@/lib/recipe";
import { drawLayout, useCanvasLoop } from "./drawLayout";
import { chosenBackground, faceXAt, keyframesOf, loopDrift, loopTime, mediaAt, placeAt, placeOf, relToOutput, snapCenter, textAnim, TEXT_STYLE, TEXT_TRANSFORM, updateTrack, zoomView } from "./editorMath";
import { overlayUrl, type Apply, type Selection, type Zone } from "./types";

// Rubriken som finish ritar den: 64 px i 1920, vit, under övre säkra zonen (ungefär).
const HOOK_SIZE = 64 / 1920;
const CAMPAIGN_SIZE = 48 / 1920;
// libass sätter Fontsize = typsnittets höjd (OS/2 usWinAscent + usWinDescent), inte em. Faktorn är
// unitsPerEm / (winAscent + winDescent) ur campaign/fonts/*.ttf, så att förhandsvisningen får serverns storlek.
const LIBASS_EM: Record<string, number> = {
  Montserrat: 1000 / (1109 + 453),
  "DM Serif Display": 1000 / (1036 + 335),
  Poppins: 1000 / (1135 + 627),
  Anton: 2048 / (2876 + 674),
  "Bebas Neue": 1000 / (950 + 350),
  "Luckiest Guy": 2048 / (2006 + 504),
  Bangers: 1000 / (1401 + 356),
};
const em = (font: string) => LIBASS_EM[font] ?? 1;
const BOX_PAD = 0.25; // som recipe_ass: rutans luft runt ordet, andel av Fontsize

type Drag = { id: string; op: "move" | "scale"; px: number; py: number; x: number; y: number; scale: number; cx: number; cy: number; key: string };

const NO_ZOOM = { zoom: 1, x: 0.5, y: 0.5 };
// Mer fel än så mellan B-roll-videon och spelhuvudet: hoppa.
const MEDIA_DRIFT_S = 0.25;
// face: hämta ansiktets punkter först när in och ut har legat still så länge (som sparningen).
const FACE_DELAY_MS = 600;

interface Props {
  /** Klippets id, för ansiktets punkter (face). */
  id: number;
  recipe: Recipe;
  t: number;
  rel: number;
  video: RefObject<HTMLVideoElement | null>;
  selection: Selection;
  onSelect: (sel: Selection) => void;
  apply: Apply;
  zone: Zone;
  /** false: kampanjen ritar ingen rubrik (hook_text). */
  headlineShown: boolean;
  /** Klippets titel, som servern ritar när rubriken är tom. */
  title: string;
}

/** Klippet i 9:16: videon beskuren som layouten säger, och lagren ovanpå. */
export function Stage({ id, recipe, t, rel, video, selection, onSelect, apply, zone, headlineShown, title }: Props) {
  const box = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const [size, setSize] = useState({ w: 360, h: 640 });
  const [guides, setGuides] = useState({ x: false, y: false });
  const [editing, setEditing] = useState<string | null>(null);
  const drag = useRef<Drag | null>(null);
  const drags = useRef(0);
  const layout = recipe.layout;
  const raw = recipe.source.kind === "raw";

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const obs = new ResizeObserver(([entry]) => setSize({ w: entry.contentRect.width, h: entry.contentRect.height }));
    obs.observe(el);
    return () => obs.disconnect();
  }, []);

  // face: ansiktets mitt över klippet, hämtad en gång per in och ut när de har lugnat sig, och sparad.
  // Tom lista: mittbeskärning som servern.
  const face = layout.mode === "face" && !raw;
  const [points, setPoints] = useState<{ t: number; x: number }[]>([]);
  const faces = useRef(new Map<string, { t: number; x: number }[]>());
  useEffect(() => {
    if (!face) return;
    const key = `${id}:${recipe.source.in}:${recipe.source.out}`;
    const known = faces.current.get(key);
    if (known) {
      setPoints(known);
      return;
    }
    let live = true;
    const timer = setTimeout(() => {
      getFaceTrack(id, recipe.source.in, recipe.source.out)
        .then((p) => {
          faces.current.set(key, p);
          if (live) setPoints(p);
        })
        .catch(() => live && setPoints([]));
    }, FACE_DELAY_MS);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [face, id, recipe.source.in, recipe.source.out]);

  const split = layout.mode === "split";
  // square och split: rubriken står i det svarta fältet ovanför bilden.
  const blackTop = split || layout.mode === "square";

  const draw = useCallback(
    (ctx: CanvasRenderingContext2D) => {
      const v = video.current;
      if (v) drawLayout(ctx, v, layout, raw, face ? faceXAt(points, v.currentTime) : null);
    },
    [video, layout, raw, face, points]
  );
  useCanvasLoop(canvas, draw);
  const zoom = zoomView(valueAt(layout.keyframes, NO_ZOOM, rel));

  const cap = captionTrack(recipe);
  const words = useMemo(() => outputWords(recipe), [recipe]);
  const list = useMemo(() => (cap ? pages(words, cap.words_per_page, cap.max_lines) : []), [cap, words]);
  const times = useMemo(() => pageTimes(list), [list]);
  const page = list[times.findIndex((p) => p.start <= t && t < p.end)];
  const duration = clipDuration(recipe);
  const texts = recipe.tracks.filter((tr): tr is TextTrack => tr.type === "text");
  const headline = texts.find((tr) => tr.role === "headline");
  const campaign = texts.find((tr) => tr.role === "campaign_text");
  const overlay = recipe.tracks.find((tr): tr is ImageTrack => tr.type === "image" && tr.role === "campaign_overlay");
  const hook = headlineShown ? headline?.text || title : "";
  // Som renderingen: fria textlager syns inte under cold open. Media och zoom ligger på källan, så de syns i hooken också.
  const pieces = useMemo(() => keptPieces(recipe), [recipe]);
  const cold = !!recipe.cold_open;
  const coldEnd = cold && pieces[0] ? pieces[0][1] - pieces[0][0] : 0;
  const free = t < coldEnd ? [] : texts.filter((tr) => !tr.role && (tr.start ?? 0) <= rel && rel < (tr.end ?? duration));
  const media = mediaAt(recipe.tracks, rel, duration);
  const capAt = cap && valueAt(cap.keyframes, { ...cap.position, scale: 1, opacity: 1 }, rel);
  const selectedId = selection?.kind === "track" ? selection.id : null;

  function startDrag(e: React.PointerEvent, id: string, op: Drag["op"]) {
    const track = recipe.tracks.find((tr) => tr.id === id);
    const base = track && placeOf(track);
    if (!base || editing === id) return;
    // Med nyckelbilder börjar dragningen där lagret syns nu.
    const at = { ...base, ...valueAt(keyframesOf(track), { x: base.x, y: base.y }, rel) };
    e.preventDefault();
    e.stopPropagation();
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    onSelect({ kind: "track", id });
    const rect = box.current!.getBoundingClientRect();
    drags.current += 1;
    drag.current = {
      id,
      op,
      px: e.clientX,
      py: e.clientY,
      ...at,
      cx: rect.left + at.x * rect.width,
      cy: rect.top + at.y * rect.height,
      key: `drag-${id}-${drags.current}`,
    };
  }

  function onMove(e: React.PointerEvent) {
    const d = drag.current;
    if (!d) return;
    if (d.op === "move") {
      const x = snapCenter(d.x + (e.clientX - d.px) / size.w);
      const y = snapCenter(d.y + (e.clientY - d.py) / size.h);
      setGuides({ x: x.snapped, y: y.snapped });
      apply(placeAt(recipe, d.id, { x: x.value, y: y.value }, rel), d.key);
    } else {
      const dist = (x: number, y: number) => Math.max(4, Math.hypot(x - d.cx, y - d.cy));
      apply(placeAt(recipe, d.id, { scale: (d.scale * dist(e.clientX, e.clientY)) / dist(d.px, d.py) }, rel), d.key);
    }
  }

  function endDrag() {
    drag.current = null;
    setGuides({ x: false, y: false });
  }

  function commitText(id: string, text: string) {
    setEditing(null);
    apply(updateTrack<TextTrack>(recipe, id, (tr) => ({ ...tr, text })));
  }

  const safe = zone === "off" ? null : SAFE_ZONES[zone];
  const H = size.h;

  return (
    <div
      ref={box}
      data-testid="stage"
      className="relative aspect-[9/16] h-full max-h-full overflow-hidden rounded-lg bg-black select-none"
      onPointerMove={onMove}
      onPointerUp={endDrag}
      onPointerCancel={endDrag}
      onPointerDown={() => onSelect(null)}
    >
      <canvas
        ref={canvas}
        width={540}
        height={960}
        className="absolute inset-0 h-full w-full"
        aria-label="Preview of the clip"
        style={zoom.zoom > 1 ? { transform: `scale(${zoom.zoom}) translate(${(0.5 - zoom.x) * 100}%, ${(0.5 - zoom.y) * 100}%)` } : undefined}
      />

      {/* B-roll och bilder: på videon, under texten. */}
      {media.map((tr) => (
        <MediaLayer
          key={tr.id}
          track={tr}
          rel={rel}
          playing={!!video.current && !video.current.paused}
          selected={selectedId === tr.id}
          onPointerDown={(e) => startDrag(e, tr.id, "move")}
          onScale={(e) => startDrag(e, tr.id, "scale")}
        />
      ))}

      {split && <BackgroundLayer name={layout.background} t={t} playing={!!video.current && !video.current.paused} />}

      {hook && (
        <div
          className={cn(
            "pointer-events-none absolute inset-x-0 px-[6%] py-[1.2%] text-center leading-tight font-extrabold text-white",
            layout.mode !== "stacked" && layout.mode !== "zoom" && !blackTop && "bg-black"
          )}
          style={{
            top: H * 0.1,
            fontSize: H * HOOK_SIZE,
            fontFamily: "Montserrat",
            ...(layout.mode === "stacked" ? outline(H * 0.003) : {}),
            // square, split: centred on the black above the picture (0 to SQUARE_TOP 420 of 1920), as finish.py _hook_top
            ...(blackTop ? { top: 0, height: (H * 420) / 1920, display: "flex", alignItems: "center", justifyContent: "center" } : {}),
          }}
        >
          {hook}
        </div>
      )}
      {campaign?.text && !overlay && (
        <div
          className="pointer-events-none absolute inset-x-0 text-center font-bold text-white"
          style={{ bottom: H * 0.2, fontSize: H * CAMPAIGN_SIZE, fontFamily: "Montserrat", ...outline(H * 0.002) }}
        >
          {campaign.text}
        </div>
      )}

      {cap?.enabled && page && capAt && (
        <Captions
          track={{ ...cap, position: { x: capAt.x, y: capAt.y }, style: { ...cap.style, size: cap.style.size * capAt.scale } }}
          opacity={capAt.opacity}
          page={page}
          t={t}
          H={H}
          selected={selectedId === cap.id}
          onPointerDown={(e) => startDrag(e, cap.id, "move")}
          onScale={(e) => startDrag(e, cap.id, "scale")}
        />
      )}

      {free.map((tr) => {
        const tf = valueAt(tr.keyframes, { opacity: 1, ...(tr.transform ?? TEXT_TRANSFORM) }, rel);
        // Animationen räknas på det färdiga klippets tid, som recipe_ass.
        const anim = textAnim(tr.animation, t, relToOutput(pieces, tr.start ?? 0, cold), relToOutput(pieces, tr.end ?? duration, cold));
        const st = tr.style ?? TEXT_STYLE;
        const fontSize = st.size * H * tf.scale * em(st.font);
        const shown = anim.chars < 1 ? tr.text.slice(0, Math.round(tr.text.length * anim.chars)) : tr.text;
        return (
          <div
            key={tr.id}
            role="button"
            tabIndex={0}
            aria-label={`Text layer: ${tr.text}`}
            onPointerDown={(e) => startDrag(e, tr.id, "move")}
            onDoubleClick={() => setEditing(tr.id)}
            onKeyDown={(e) => e.key === "Enter" && setEditing(tr.id)}
            className={cn(
              "absolute cursor-move rounded px-1 whitespace-pre outline-none focus-visible:ring-2 focus-visible:ring-white",
              selectedId === tr.id && "ring-1 ring-brand"
            )}
            style={{
              left: tf.x * size.w,
              top: (tf.y + anim.dy) * H,
              transform: `translate(-50%, -50%) rotate(${tf.rotate}deg) scale(${anim.scale})`,
              opacity: tf.opacity * anim.opacity,
              fontSize,
              fontFamily: st.font,
              fontWeight: 800,
              color: st.color,
              ...outline(0.004 * H * tf.scale, st.stroke), // som recipe_ass: \bord 0,004 av höjden
            }}
          >
            {editing === tr.id ? (
              <input
                autoFocus
                defaultValue={tr.text}
                aria-label="Text"
                onPointerDown={(e) => e.stopPropagation()}
                onBlur={(e) => commitText(tr.id, e.currentTarget.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") commitText(tr.id, e.currentTarget.value);
                  if (e.key === "Escape") setEditing(null);
                }}
                className="w-[8em] bg-black/60 text-center outline-none"
                style={{ font: "inherit", color: "inherit" }}
              />
            ) : (
              shown
            )}
            {selectedId === tr.id && editing !== tr.id && <ScaleHandle onPointerDown={(e) => startDrag(e, tr.id, "scale")} />}
          </div>
        );
      })}

      {overlay && (
        // eslint-disable-next-line @next/next/no-img-element -- kampanjens overlay från servern, ovanpå undertexten som i finish.
        <img src={overlayUrl(overlay.src)} alt="" className="pointer-events-none absolute inset-x-0 top-0 w-full" />
      )}

      {safe && (
        <div className="pointer-events-none absolute inset-0" aria-hidden>
          <div className="absolute inset-x-0 top-0 bg-black/35" style={{ height: `${safe.y[0] * 100}%` }} />
          <div className="absolute inset-x-0 bottom-0 bg-black/35" style={{ height: `${(1 - safe.y[1]) * 100}%` }} />
          <div className="absolute left-0 bg-black/35" style={{ top: `${safe.y[0] * 100}%`, bottom: `${(1 - safe.y[1]) * 100}%`, width: `${safe.x[0] * 100}%` }} />
          <div className="absolute right-0 bg-black/35" style={{ top: `${safe.y[0] * 100}%`, bottom: `${(1 - safe.y[1]) * 100}%`, width: `${(1 - safe.x[1]) * 100}%` }} />
        </div>
      )}
      {guides.x && <div className="pointer-events-none absolute inset-y-0 left-1/2 w-px bg-brand" aria-hidden />}
      {guides.y && <div className="pointer-events-none absolute inset-x-0 top-1/2 h-px bg-brand" aria-hidden />}
    </div>
  );
}

/** Kontur som i ASS: bredd w åt alla håll. */
function outline(w: number, color = "#000"): CSSProperties {
  return { WebkitTextStroke: `${w * 2}px ${color}`, paintOrder: "stroke fill" };
}

function ScaleHandle({ onPointerDown }: { onPointerDown: (e: React.PointerEvent) => void }) {
  return (
    <span
      aria-hidden
      onPointerDown={onPointerDown}
      className="absolute -right-2 -bottom-2 size-3 cursor-nwse-resize rounded-sm border border-white bg-brand"
    />
  );
}

/** split: den tysta bakgrundsvideon i undre halvan. Följer det färdiga klippets tid t, så att den inte hoppar vid klippningar. */
function BackgroundLayer({ name, t, playing }: { name: string | null | undefined; t: number; playing: boolean }) {
  const ref = useRef<HTMLVideoElement>(null);
  const [files, setFiles] = useState<BackgroundFile[]>([]);
  // Hämtas igen när valet ändras, så att en ny uppladdad fil finns med.
  useEffect(() => {
    let live = true;
    listBackgrounds()
      .then((list) => live && setFiles(list))
      .catch(() => {}); // BackgroundPicker visar felet
    return () => {
      live = false;
    };
  }, [name]);
  const file = chosenBackground(files, name);
  const duration = file?.duration_s ?? 0;
  const at = loopTime(t, duration);
  useEffect(() => {
    const v = ref.current;
    if (!v) return;
    if (loopDrift(v.currentTime, at, duration) > MEDIA_DRIFT_S) v.currentTime = at;
    if (playing && v.paused) v.play().catch(() => {});
    if (!playing && !v.paused) v.pause();
  }, [at, playing, duration, file?.file]);
  if (!file) return null;
  return (
    <video
      key={file.file}
      ref={ref}
      src={api.campaign.proxied(file.url)}
      muted
      loop
      playsInline
      preload="auto"
      aria-hidden
      className="pointer-events-none absolute inset-x-0 bottom-0 h-1/2 w-full object-cover"
    />
  );
}

/** En bild eller tyst video ovanpå videon. scale 1 är hela bildens bredd. Videon följer spelhuvudet från sin början vid start. */
function MediaLayer({
  track,
  rel,
  playing,
  selected,
  onPointerDown,
  onScale,
}: {
  track: MediaTrack;
  rel: number;
  playing: boolean;
  selected: boolean;
  onPointerDown: (e: React.PointerEvent) => void;
  onScale: (e: React.PointerEvent) => void;
}) {
  const ref = useRef<HTMLVideoElement>(null);
  const tf = valueAt(track.keyframes, { opacity: 1, ...track.transform }, rel);
  const at = rel - track.start;
  useEffect(() => {
    const v = ref.current;
    if (!v) return;
    if (Math.abs(v.currentTime - at) > MEDIA_DRIFT_S) v.currentTime = at;
    if (playing && v.paused) v.play().catch(() => {});
    if (!playing && !v.paused) v.pause();
  }, [at, playing]);
  const style: CSSProperties = { width: "100%", display: "block" };
  return (
    <div
      role="button"
      tabIndex={0}
      aria-label={`Media: ${track.src.split("/").at(-1)}`}
      onPointerDown={onPointerDown}
      className={cn("absolute cursor-move outline-none focus-visible:ring-2 focus-visible:ring-white", selected && "ring-1 ring-brand")}
      style={{
        left: `${tf.x * 100}%`,
        top: `${tf.y * 100}%`,
        width: `${tf.scale * 100}%`,
        transform: `translate(-50%, -50%) rotate(${tf.rotate}deg)`,
        opacity: tf.opacity,
      }}
    >
      {track.kind === "video" ? (
        <video ref={ref} src={mediaUrl(track.src)} muted playsInline preload="auto" style={style} />
      ) : (
        // eslint-disable-next-line @next/next/no-img-element -- en uppladdad fil från servern.
        <img src={mediaUrl(track.src)} alt="" draggable={false} style={style} />
      )}
      {selected && <ScaleHandle onPointerDown={onScale} />}
    </div>
  );
}

/** Sidan av undertexten som syns vid t, med färgerna som animationen säger. */
function Captions({
  track,
  opacity,
  page,
  t,
  H,
  selected,
  onPointerDown,
  onScale,
}: {
  track: CaptionTrack;
  opacity: number;
  page: CaptionTrack["words"][];
  t: number;
  H: number;
  selected: boolean;
  onPointerDown: (e: React.PointerEvent) => void;
  onScale: (e: React.PointerEvent) => void;
}) {
  const st = track.style;
  const size = st.size * H;
  const pad = BOX_PAD * size; // libass ritar rutan utan att flytta orden: luften åt sidorna tas tillbaka med marginalen
  return (
    <div
      role="button"
      tabIndex={0}
      aria-label="Captions"
      data-caption-preview
      onPointerDown={onPointerDown}
      className={cn(
        "absolute max-w-[92%] cursor-move rounded text-center leading-tight outline-none focus-visible:ring-2 focus-visible:ring-white",
        selected && "ring-1 ring-brand"
      )}
      style={{
        left: `${track.position.x * 100}%`,
        top: `${track.position.y * 100}%`,
        transform: "translate(-50%, -50%)",
        opacity,
        fontFamily: st.font,
        fontSize: size * em(st.font), // radavstånd och mellanslag i samma storlek som orden
        fontWeight: 800,
        textTransform: st.uppercase ? "uppercase" : undefined,
        textShadow: st.shadow ? `0 ${H * 0.004}px ${H * 0.006}px rgba(0,0,0,0.8)` : undefined,
      }}
    >
      {page.map((line, i) => (
        <div key={i} className="whitespace-nowrap">
          {line.map((w, j) => {
            const color = wordColor(track, w, t);
            const active = w.start <= t && t < w.end;
            return (
              <span key={`${w.start}-${j}`}>
                <span
                  style={{
                    fontSize: size * (w.style?.scale ?? 1) * em(st.font),
                    padding: active && st.box ? `${pad}px` : undefined,
                    margin: active && st.box ? `0 ${-pad}px` : undefined,
                    color: color ?? "transparent",
                    visibility: color ? undefined : "hidden",
                    background: active && st.box ? st.box : undefined,
                    ...outline(st.stroke_width * H, st.stroke),
                  }}
                >
                  {w.text}
                </span>{" "}
              </span>
            );
          })}
        </div>
      ))}
      {selected && <ScaleHandle onPointerDown={onScale} />}
    </div>
  );
}
