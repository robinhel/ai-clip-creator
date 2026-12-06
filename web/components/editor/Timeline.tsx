"use client";

import { useEffect, useRef, useState } from "react";
import { getChat, getWaveform } from "@/lib/api";
import { captionTrack, normalizeCuts, clipDuration, type Recipe, type TextTrack } from "@/lib/recipe";
import { cn } from "@/lib/utils";
import { clamp, fmtTime, isCut, moveIn } from "./editorMath";
import type { Apply, Selection } from "./types";

const MIN_LEN = 1;
const STEP = 0.1;

type Drag = "in" | "out" | "seek" | null;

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

/** Tidslinjen i källans tid: videospåret med ljudvåg och chatt, ett spår per lager, in och ut, spelhuvudet. */
export function Timeline({ id, recipe, rel, apply, seekRel, selection, onSelect }: Props) {
  const { source } = recipe;
  // Sikten följer bara klippet när ingen drar, så att handtagen inte springer iväg under musen.
  const [frozen, setFrozen] = useState<[number, number] | null>(null);
  const view = frozen ?? viewOf(recipe);
  const [peaks, setPeaks] = useState<number[]>([]);
  const [chat, setChat] = useState<number[]>([]);
  const track = useRef<HTMLDivElement>(null);
  const drag = useRef<Drag>(null);
  const drags = useRef(0);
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

  const timeAt = (clientX: number) => {
    const r = track.current!.getBoundingClientRect();
    return a + clamp((clientX - r.left) / r.width, 0, 1) * span;
  };

  function setIn(abs: number, merge?: string) {
    apply(moveIn(recipe, clamp(abs, source.min, source.out - MIN_LEN)), merge);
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
    drags.current += 1;
    if (what !== "seek") setFrozen(view);
    if (what === "seek") seekRel(timeAt(e.clientX) - source.in);
  }
  function move(e: React.PointerEvent) {
    const abs = timeAt(e.clientX);
    if (drag.current === "seek") seekRel(clamp(abs, source.in, source.out) - source.in);
    else if (drag.current === "in") setIn(abs, `trim-in-${drags.current}`);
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

  const cuts = normalizeCuts(recipe.cuts, clipDuration(recipe));
  const words = captionTrack(recipe)?.words ?? [];
  const texts = recipe.tracks.filter((tr): tr is TextTrack => tr.type === "text");
  const maxChat = Math.max(1, ...chat);
  const sel = selection?.kind === "track" ? selection.id : null;
  const at = source.in + rel;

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
          {cuts.map((c, i) => (
            <div
              key={i}
              title={`Removed (${c.why})`}
              className="absolute inset-y-0 bg-[#3a3a42]/90"
              style={{ left: pct(source.in + c.start), width: width(c.start, c.end) }}
            />
          ))}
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
        <Lane label="Captions" active={sel === "captions"} onClick={() => onSelect({ kind: "track", id: "captions" })}>
          {words.map((w, i) => (
            <div
              key={i}
              className={cn("absolute inset-y-1 rounded-sm", isCut(w, cuts) ? "bg-[#3a3a42]" : "bg-white/40")}
              style={{ left: pct(source.in + w.start), width: width(w.start, w.end) }}
            />
          ))}
        </Lane>
        {texts.map((tr) => {
          const s = tr.role ? 0 : (tr.start ?? 0);
          const e = tr.role ? clipDuration(recipe) : (tr.end ?? clipDuration(recipe));
          return (
            <Lane key={tr.id} label={label(tr)} active={sel === tr.id} onClick={() => onSelect({ kind: "track", id: tr.id })}>
              <div
                className={cn("absolute inset-y-1 truncate rounded-sm px-1 text-[10px] leading-4", tr.role ? "bg-good/40" : "bg-brand/50")}
                style={{ left: pct(source.in + s), width: width(s, e) }}
              >
                {tr.text}
              </div>
            </Lane>
          );
        })}

        {/* Spelhuvudet och handtagen för in och ut. */}
        <span className="pointer-events-none absolute -inset-y-1 w-0.5 rounded bg-white" style={{ left: pct(at) }} aria-hidden />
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
}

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
