"use client";

import { memo, useEffect, useRef, useState, type CSSProperties } from "react";
import { getChat, getWaveform, listMusic } from "@/lib/api";
import {
  captionTrack,
  normalizeCuts,
  clipDuration,
  mediaLanes,
  removeKeyframe,
  setKeyframe,
  type Keyframe,
  type LayoutKeyframe,
  type MediaTrack,
  type MusicTrack,
  type Recipe,
  type SfxTrack,
  type TextTrack,
  type Track,
} from "@/lib/recipe";
import { cn } from "@/lib/utils";
import { clamp, dragIn, fmtTime, isCut, keyframesOf, moveIn, moveSpan, updateTrack, withKeyframes } from "./editorMath";
import { effectKind, effectTexts, ownZoom, type EffectKind } from "./effects";
import type { Apply, Selection } from "./types";

const MIN_LEN = 1;
const STEP = 0.1;
// En ljudeffekt har ingen längd i receptet: så bred syns den.
const SFX_S = 1;
/** Nyckelbilderna för zoom och panorering ligger i layouten, inte i ett spår. */
const LAYOUT = "layout";
/** Effektljudens färger, så att sorterna går att skilja åt när namnet inte får plats. */
const KIND_COLORS: Record<EffectKind, string> = {
  Riser: "bg-[#c2410c]",
  Hit: "bg-[#b91c1c]",
  Whoosh: "bg-[#0369a1]",
  Pop: "bg-[#a21caf]",
  Tick: "bg-[#4d7c0f]",
  Ding: "bg-[#0f766e]",
  Thud: "bg-[#57534e]",
};

/** Effekterna är många och smala: namnet får sticka ut ur sin ruta. */
const TIGHT = "px-0.5 whitespace-nowrap text-clip";

type SpanOp = "move" | "start" | "end";
type Drag =
  | "in"
  | "out"
  | "seek"
  | { kind: "layer"; id: string; op: SpanOp; x: number; start: number; end: number; key: string }
  | { kind: "keyframe"; id: string; x: number; t0: number; t: number; key: string }
  | null;

/** Lagrets tider på tidslinjen (från source.in). null: lagret går inte att dra. */
function spanOf(tr: Track, duration: number): { start: number; end: number } | null {
  if (tr.type === "text") return tr.role ? null : { start: tr.start ?? 0, end: tr.end ?? duration };
  if (tr.type === "media" || tr.type === "music") return { start: tr.start, end: tr.end ?? duration };
  if (tr.type === "sfx") return { start: tr.start, end: Math.min(duration, tr.start + SFX_S) };
  return null;
}

/** Lagret med nya tider. En ljudeffekt flyttas bara. Musik och media som slutar vid klippets slut behåller end null. */
function withSpan(tr: Track, span: { start: number; end: number }, duration: number): Track {
  if (tr.type === "sfx") return { ...tr, start: span.start };
  if (tr.type === "music" || tr.type === "media") return { ...tr, start: span.start, end: tr.end == null && span.end >= duration ? null : span.end };
  return { ...tr, ...span } as Track;
}

interface Props {
  id: number;
  recipe: Recipe;
  rel: number;
  apply: Apply;
  seekRel: (rel: number) => void;
  selection: Selection;
  onSelect: (sel: Selection) => void;
}

/** Sikten: klippet med luft på båda sidor, inom source.min och source.max. */
function viewOf(recipe: Recipe): [number, number] {
  const { in: a, out: b, min, max } = recipe.source;
  const pad = Math.max(5, (b - a) * 0.25);
  return [Math.max(min, a - pad), Math.min(max, b + pad)];
}

/** Spelhuvudet flyttas för varje bildruta med en CSS-variabel, så att lagren bara ritas om när något ändras. */
export function Timeline({ rel, ...rest }: Props) {
  return (
    <div style={{ "--rel": rel } as CSSProperties}>
      <Lanes {...rest} />
    </div>
  );
}

/** Tidslinjen i källans tid: videospåret med ljudvåg och chatt, ett spår per lager, in och ut, spelhuvudet. */
const Lanes = memo(function Lanes({ id, recipe, apply, seekRel, selection, onSelect }: Omit<Props, "rel">) {
  const { source } = recipe;
  // Sikten följer bara klippet när ingen drar, så att handtagen inte springer iväg under musen.
  const [frozen, setFrozen] = useState<[number, number] | null>(null);
  const view = frozen ?? viewOf(recipe);
  const [peaks, setPeaks] = useState<number[]>([]);
  const [chat, setChat] = useState<number[]>([]);
  // Låtarnas titlar efter id, för musik och ljudeffekter. Saknas titeln visas id.
  const [titles, setTitles] = useState<Record<string, string>>({});
  const track = useRef<HTMLDivElement>(null);
  const drag = useRef<Drag>(null);
  const drags = useRef(0);
  // Receptet där draget av starten började.
  const dragFrom = useRef(recipe);
  const [a, b] = view;
  const span = Math.max(b - a, 0.001);
  const pct = (abs: number) => `${((abs - a) / span) * 100}%`;
  const width = (s: number, e: number) => `${((e - s) / span) * 100}%`;

  useEffect(() => {
    let live = true;
    getWaveform(id, a, b, 400)
      .then((r) => live && setPeaks(r.peaks))
      .catch(() => live && setPeaks([]));
    getChat(id, a, b, 200)
      .then((r) => live && setChat(r.counts))
      .catch(() => live && setChat([]));
    return () => {
      live = false;
    };
  }, [id, a, b]);

  useEffect(() => {
    let live = true;
    listMusic(id)
      .then((r) => live && setTitles(Object.fromEntries(r.tracks.map((s) => [s.id, s.title]))))
      .catch(() => {});
    return () => {
      live = false;
    };
  }, [id]);
  const song = (src: string) => titles[src] ?? src;

  const timeAt = (clientX: number) => {
    const r = track.current!.getBoundingClientRect();
    return a + clamp((clientX - r.left) / r.width, 0, 1) * span;
  };

  function setIn(abs: number, merge?: string) {
    apply(moveIn(recipe, clamp(abs, source.min, source.out - MIN_LEN)), merge);
  }
  function dragStart(abs: number) {
    apply(dragIn(dragFrom.current, recipe, clamp(abs, source.min, source.out - MIN_LEN)), `trim-in-${drags.current}`);
  }
  function setOut(abs: number, merge?: string) {
    apply({ ...recipe, source: { ...source, out: clamp(abs, source.in + MIN_LEN, source.max) } }, merge);
  }

  function down(e: React.PointerEvent, what: Exclude<Drag, null>) {
    e.preventDefault();
    e.stopPropagation();
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    (e.currentTarget as HTMLElement).focus();
    drag.current = what;
    dragFrom.current = recipe;
    drags.current += 1;
    if (what !== "seek") setFrozen(view);
    if (what === "seek") seekRel(timeAt(e.clientX) - source.in);
  }
  function grab(e: React.PointerEvent, next: Exclude<Drag, string | null>) {
    e.preventDefault();
    e.stopPropagation();
    // Tidslinjen fångar musen: en effekttext byter rad när den blir Robins egen, och då försvinner elementet han drar i.
    track.current!.setPointerCapture(e.pointerId);
    drags.current += 1;
    drag.current = { ...next, key: `${next.key}-${drags.current}` };
    setFrozen(view);
  }
  function downLayer(e: React.PointerEvent, tr: Track, op: SpanOp) {
    const span = spanOf(tr, duration);
    onSelect({ kind: "track", id: tr.id });
    if (span) grab(e, { kind: "layer", id: tr.id, op, x: e.clientX, ...span, key: `layer-${tr.id}` });
  }
  function downKeyframe(e: React.PointerEvent, id: string, t: number) {
    if (id !== LAYOUT) onSelect({ kind: "track", id });
    seekRel(t);
    grab(e, { kind: "keyframe", id, x: e.clientX, t0: t, t, key: `keyframe-${id}` });
  }
  function moveKeyframe(d: Extract<Drag, { kind: "keyframe" }>, t: number) {
    const move = <K extends Keyframe | LayoutKeyframe>(list: K[] | undefined): K[] => {
      const old = list?.find((k) => Math.abs(k.t - d.t) < 1e-3);
      return old ? setKeyframe(removeKeyframe(list, d.t), { ...old, t }) : (list ?? []);
    };
    const zooms = recipe.layout.keyframes ?? [];
    if (d.id === LAYOUT) apply({ ...recipe, layout: { ...recipe.layout, keyframes: ownZoom(zooms, move(zooms)) } }, d.key);
    else apply(withKeyframes(recipe, d.id, move(keyframesOf(recipe.tracks.find((tr) => tr.id === d.id)))), d.key);
    d.t = t;
  }
  function move(e: React.PointerEvent) {
    const abs = timeAt(e.clientX);
    const d = drag.current;
    if (d && typeof d === "object") {
      const delta = abs - timeAt(d.x);
      if (d.kind === "keyframe") return moveKeyframe(d, Math.round(clamp(d.t0 + delta, 0, duration) * 1000) / 1000);
      const span = moveSpan(d, d.op, delta, duration);
      return apply(updateTrack<Track>(recipe, d.id, (tr) => withSpan(tr, span, duration)), d.key);
    }
    if (drag.current === "seek") seekRel(clamp(abs, source.in, source.out) - source.in);
    else if (drag.current === "in") dragStart(abs);
    else if (drag.current === "out") setOut(abs, `trim-out-${drags.current}`);
  }
  function up() {
    setFrozen(null);
    drag.current = null;
  }
  function key(e: React.KeyboardEvent, which: "in" | "out") {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault();
    e.stopPropagation();
    const d = (e.key === "ArrowLeft" ? -1 : 1) * (e.shiftKey ? 1 : STEP);
    if (which === "in") setIn(source.in + d, "trim-in-key");
    else setOut(source.out + d, "trim-out-key");
  }

  const duration = clipDuration(recipe);
  const cuts = normalizeCuts(recipe.cuts, duration);
  const words = captionTrack(recipe)?.words ?? [];
  const popups = effectTexts(recipe);
  const texts = recipe.tracks.filter((tr): tr is TextTrack => tr.type === "text" && !popups.includes(tr));
  const layers = (type: "music" | "sfx") => recipe.tracks.filter((tr): tr is MediaTrack | MusicTrack | SfxTrack => tr.type === type);
  const selCut = selection?.kind === "cut" ? recipe.cuts[selection.index] : undefined;
  const diamonds = (id: string, list: { t: number }[] | undefined) =>
    (list ?? []).map((k) => (
      <button
        key={k.t}
        type="button"
        aria-label={`Keyframe at ${fmtTime(k.t)}. Drag to move.`}
        title={`Keyframe ${fmtTime(k.t)}`}
        onPointerDown={(e) => downKeyframe(e, id, k.t)}
        className="absolute top-1/2 z-10 size-2.5 -translate-x-1/2 -translate-y-1/2 rotate-45 cursor-ew-resize border border-black bg-warn outline-none focus-visible:ring-2 focus-visible:ring-white"
        style={{ left: pct(source.in + k.t) }}
      />
    ));
  const bar = (tr: Track, text: string, color: string, name = text) => {
    const span = spanOf(tr, duration);
    if (!span) return null;
    const edges = tr.type !== "sfx";
    return (
      <div
        className={cn("absolute inset-y-1 cursor-grab truncate rounded-sm px-1.5 text-[10px] leading-4", color)}
        style={{ left: pct(source.in + span.start), width: width(span.start, span.end) }}
        onPointerDown={(e) => downLayer(e, tr, "move")}
        title={`${name}. Drag to move${edges ? ", drag an edge to change start or end" : ""}.`}
      >
        {edges && <span aria-hidden onPointerDown={(e) => downLayer(e, tr, "start")} className="absolute inset-y-0 left-0 w-1.5 cursor-ew-resize bg-white/30" />}
        {text}
        {edges && <span aria-hidden onPointerDown={(e) => downLayer(e, tr, "end")} className="absolute inset-y-0 right-0 w-1.5 cursor-ew-resize bg-white/30" />}
      </div>
    );
  };
  const maxChat = Math.max(1, ...chat);
  const sel = selection?.kind === "track" ? selection.id : null;

  const row = "relative h-6 rounded bg-[#1d1d23]";
  const clipBox = { left: pct(source.in), width: width(source.in, source.out) };

  return (
    <div className="select-none" onPointerMove={move} onPointerUp={up} onPointerCancel={up}>
      <div className="mb-1 flex justify-between text-[11px] text-muted-foreground tabular-nums">
        <span>{fmtTime(a)}</span>
        <span>
          In {fmtTime(source.in)} · Out {fmtTime(source.out)}
        </span>
        <span>{fmtTime(b)}</span>
      </div>
      <div ref={track} className="relative space-y-1" onPointerDown={(e) => down(e, "seek")} data-testid="timeline">
        {/* Videospåret: ljudvågen, det som blir klippet och de strukna delarna som grå luckor. */}
        <div className={cn(row, "h-12 overflow-hidden")}>
          <svg className="absolute inset-0 h-full w-full" preserveAspectRatio="none" viewBox={`0 0 ${peaks.length || 1} 100`} aria-hidden>
            {peaks.map((p, i) => (
              <rect key={i} x={i} y={50 - p * 48} width={0.8} height={Math.max(1, p * 96)} fill="rgba(255,255,255,0.35)" />
            ))}
          </svg>
          <div className="absolute inset-y-0 border-y-2 border-brand bg-brand/15" style={clipBox} />
          {cuts.map((c, i) => {
            const index = recipe.cuts.findIndex((x) => Math.abs(x.start - c.start) < 1e-6);
            const transition = c.transition ?? "none";
            return (
              <div
                key={i}
                title={`Removed (${c.why}). Transition: ${transition}. Click to change it.`}
                className={cn("absolute inset-y-0 cursor-pointer bg-[#3a3a42]/90", selCut && selCut.start === c.start && "ring-1 ring-brand")}
                style={{ left: pct(source.in + c.start), width: width(c.start, c.end) }}
                onPointerDown={() => index >= 0 && onSelect({ kind: "cut", index })}
              >
                {/* Skarvens övergång: svart för fade, vitt för flash. */}
                {transition !== "none" && (
                  <span
                    aria-label={`Transition ${transition}`}
                    className={cn("absolute inset-y-0 -right-1 w-2 rounded-sm border border-white/60", transition === "flash" ? "bg-white" : "bg-black")}
                  />
                )}
              </div>
            );
          })}
          {recipe.cold_open && (
            <div
              title="Cold open: plays first"
              className="absolute top-0 h-1.5 bg-warn"
              style={{ left: pct(source.in + recipe.cold_open[0]), width: width(...recipe.cold_open) }}
            />
          )}
        </div>
        {/* Chatten: meddelanden per del, under videospåret. */}
        <div className={cn(row, "h-5 overflow-hidden")} aria-label="Chat activity">
          <svg className="absolute inset-0 h-full w-full" preserveAspectRatio="none" viewBox={`0 0 ${chat.length || 1} 100`} aria-hidden>
            {chat.map((c, i) => (
              <rect key={i} x={i} y={100 - (c / maxChat) * 100} width={0.9} height={(c / maxChat) * 100} fill="rgba(145,70,255,0.7)" />
            ))}
          </svg>
        </div>
        {(recipe.layout.keyframes?.length ?? 0) > 0 && (
          <Lane label="Zoom and pan" active={false} onClick={() => {}}>
            {diamonds(LAYOUT, recipe.layout.keyframes)}
          </Lane>
        )}
        <Lane label="Captions" active={sel === "captions"} onClick={() => onSelect({ kind: "track", id: "captions" })}>
          {diamonds("captions", captionTrack(recipe)?.keyframes)}
          {words.map((w, i) => (
            <div
              key={i}
              className={cn("absolute inset-y-1 rounded-sm", isCut(w, cuts) ? "bg-[#3a3a42]" : "bg-white/40")}
              style={{ left: pct(source.in + w.start), width: width(w.start, w.end) }}
            />
          ))}
        </Lane>
        {texts.map((tr) => (
          <Lane key={tr.id} label={label(tr)} active={sel === tr.id} onClick={() => onSelect({ kind: "track", id: tr.id })}>
            {tr.role ? (
              <div className="absolute inset-y-1 truncate rounded-sm bg-good/40 px-1 text-[10px] leading-4" style={{ left: pct(source.in), width: width(0, duration) }}>
                {tr.text}
              </div>
            ) : (
              bar(tr, tr.text, "bg-brand/50")
            )}
            {diamonds(tr.id, tr.keyframes)}
          </Lane>
        ))}
        {/* Effekternas ord på en rad: de är många och korta. */}
        {popups.length > 0 && (
          <Lane label="Effect words" active={popups.some((tr) => tr.id === sel)} onClick={() => {}}>
            {popups.map((tr) => (
              <span key={tr.id} className="contents">
                {bar(tr, tr.text, cn(TIGHT, "bg-brand/50", sel === tr.id && "ring-1 ring-white"), `Effect word: ${tr.text}`)}
              </span>
            ))}
          </Lane>
        )}
        {mediaLanes(recipe.tracks).map(({ montage, tracks }) =>
          montage ? (
            <Lane key="montage" label="Montage" active={tracks.some((tr) => tr.id === sel)} onClick={() => {}}>
              {tracks.map((tr) => (
                <span key={tr.id} className="contents">
                  {bar(tr, tr.src.split("/").at(-1) ?? "", cn("bg-[#0e7490]/70", sel === tr.id && "ring-1 ring-white"))}
                </span>
              ))}
            </Lane>
          ) : (
            tracks.map((tr) => (
              <Lane key={tr.id} label={`Media: ${tr.src.split("/").at(-1)}`} active={sel === tr.id} onClick={() => onSelect({ kind: "track", id: tr.id })}>
                {bar(tr, `${tr.kind === "video" ? "Video" : "Image"}: ${tr.src.split("/").at(-1)}`, "bg-[#0e7490]/70")}
                {diamonds(tr.id, keyframesOf(tr))}
              </Lane>
            ))
          ),
        )}
        {layers("music").map((tr) => (
          <Lane key={tr.id} label={`Music: ${song(tr.src)}`} active={sel === tr.id} onClick={() => onSelect({ kind: "track", id: tr.id })}>
            {bar(tr, `Music: ${song(tr.src)}`, "bg-[#7c3aed]/60")}
          </Lane>
        ))}
        {layers("sfx").length > 0 && (
          <Lane label="Sound effects" active={layers("sfx").some((tr) => tr.id === sel)} onClick={() => {}}>
            {layers("sfx").map((tr) => {
              const kind = effectKind(tr.src);
              const name = song(tr.src);
              return (
                <span key={tr.id} className="contents">
                  {bar(tr, kind ?? name, cn(kind ? [TIGHT, KIND_COLORS[kind]] : "bg-[#b45309]/70", sel === tr.id && "ring-1 ring-white"), `${name}, ${fmtTime(tr.start)}`)}
                </span>
              );
            })}
          </Lane>
        )}

        {/* Spelhuvudet och handtagen för in och ut. */}
        <span className="pointer-events-none absolute -inset-y-1 w-0.5 rounded bg-white" style={{ left: `calc(${pct(source.in)} + var(--rel) * ${100 / span}%)` }} aria-hidden />
        {(["in", "out"] as const).map((which) => {
          const t = which === "in" ? source.in : source.out;
          return (
            <div
              key={which}
              role="slider"
              tabIndex={0}
              aria-label={which === "in" ? "Clip start" : "Clip end"}
              aria-valuemin={which === "in" ? source.min : source.in + MIN_LEN}
              aria-valuemax={which === "in" ? source.out - MIN_LEN : source.max}
              aria-valuenow={t}
              aria-valuetext={fmtTime(t)}
              onPointerDown={(e) => down(e, which)}
              onKeyDown={(e) => key(e, which)}
              className={cn(
                "absolute top-0 grid h-12 w-3 cursor-ew-resize place-items-center rounded-md bg-brand outline-none focus-visible:ring-2 focus-visible:ring-white",
                which === "in" && "-translate-x-full"
              )}
              style={{ left: pct(t) }}
            >
              <span className="h-5 w-0.5 rounded bg-white/80" aria-hidden />
            </div>
          );
        })}
      </div>
    </div>
  );
});

function label(tr: TextTrack): string {
  if (tr.role === "headline") return "Headline";
  if (tr.role === "campaign_text") return "Campaign text";
  return `Text: ${tr.text}`;
}

function Lane({ label, active, onClick, children }: { label: string; active: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <div
      className={cn("relative h-6 rounded bg-[#1d1d23]", active && "ring-1 ring-brand")}
      title={label}
      // Klick på ett lager markerar det; tidslinjen under flyttar spelhuvudet som vanligt.
      onPointerDown={onClick}
    >
      {children}
    </div>
  );
}
