"use client";

import { useCallback, useRef, useState, type RefObject } from "react";
import { Loader2, Save } from "lucide-react";
import { Button } from "@/components/ui/button";
import { api, listEditing } from "@/lib/api";
import type { Box, Layout, Recipe } from "@/lib/recipe";
import { cn } from "@/lib/utils";
import { useCanvasLoop } from "./drawLayout";
import { clamp, fitBox, panelAspect, toPixels } from "./editorMath";
import { RangeField } from "./fields";
import type { Apply } from "./types";

const MODES: { value: Layout["mode"]; label: string }[] = [
  { value: "stacked", label: "Camera on top" },
  { value: "center", label: "Center" },
  { value: "webcam", label: "Webcam" },
  { value: "fit", label: "Whole frame" },
  { value: "zoom", label: "Zoom" },
];

type Kind = "webcam" | "game";
type Drag = { kind: Kind; op: "move" | "resize"; px: number; py: number; start: Box; key: string };

const DEFAULTS: Record<Kind, Box> = { webcam: [0.72, 0.68, 0.24, 0.3], game: [0.2, 0, 0.6, 1] };

interface Props {
  recipe: Recipe;
  apply: Apply;
  video: RefObject<HTMLVideoElement | null>;
}

/** Läget och rutorna på en bild ur källan. Rutorna har panelens form, så att bilden inte dras ut. */
export function LayoutPanel({ recipe, apply, video }: Props) {
  const { layout, source } = recipe;
  const area = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const drag = useRef<Drag | null>(null);
  const drags = useRef(0);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<{ ok: boolean; text: string } | null>(null);
  const boxes = layout.mode === "stacked" || layout.mode === "webcam" ? (["webcam", "game"] as const) : layout.mode === "zoom" ? (["game"] as const) : [];
  const aspect = (kind: Kind) => (layout.mode === "zoom" ? 1080 / 1920 : panelAspect(kind, layout.split));
  const boxOf = (kind: Kind): Box => (kind === "webcam" ? layout.webcam : layout.game) ?? fitBox(DEFAULTS[kind], aspect(kind), source.width, source.height);
  const withBox = (kind: Kind, box: Box): Recipe => ({ ...recipe, layout: { ...layout, [kind]: box } });
  const raw = source.kind === "raw";

  const draw = useCallback(
    (ctx: CanvasRenderingContext2D) => {
      const v = video.current;
      if (v && v.readyState >= 2) ctx.drawImage(v, 0, 0, ctx.canvas.width, ctx.canvas.height);
    },
    [video]
  );
  useCanvasLoop(canvas, draw);

  function down(e: React.PointerEvent, kind: Kind, op: Drag["op"]) {
    e.preventDefault();
    e.stopPropagation();
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    drags.current += 1;
    drag.current = { kind, op, px: e.clientX, py: e.clientY, start: boxOf(kind), key: `box-${kind}-${drags.current}` };
  }

  function move(e: React.PointerEvent) {
    const d = drag.current;
    if (!d) return;
    const r = area.current!.getBoundingClientRect();
    const dx = (e.clientX - d.px) / r.width;
    const dy = (e.clientY - d.py) / r.height;
    const [x, y, w, h] = d.start;
    if (d.op === "move") {
      apply(withBox(d.kind, [clamp(x + dx, 0, 1 - w), clamp(y + dy, 0, 1 - h), w, h]), d.key);
      return;
    }
    // Hörnet dras: övre vänstra hörnet står still, och formen följer panelen.
    const ratio = source.width / (aspect(d.kind) * source.height); // höjd per bredd, i andelar
    const nw = Math.min(clamp(w + dx, 0.03, 1 - x), (1 - y) / ratio);
    apply(withBox(d.kind, [x, y, nw, nw * ratio]), d.key);
  }

  function setMode(mode: Layout["mode"]) {
    apply({ ...recipe, layout: { ...layout, mode } });
  }

  function setSplit(split: number) {
    const fit = (kind: Kind) => fitBox(boxOf(kind), panelAspect(kind, split), source.width, source.height);
    apply({ ...recipe, layout: { ...layout, split, webcam: fit("webcam"), game: fit("game") } }, "layout-split");
  }

  async function saveForStreamer() {
    setBusy(true);
    setNote(null);
    try {
      const item = (await listEditing()).find((x) => x.clip_id === recipe.clip_id);
      if (!item) throw new Error("Could not find the clip's campaign.");
      const old = await api.campaign.profile.reframe(item.profile);
      const cam = toPixels(boxOf("webcam"), source.width, source.height);
      const others = (old.webcam_rects ?? []).filter((r) => r.some((v, i) => v !== cam[i]));
      await api.campaign.profile.saveReframe(item.profile, {
        // Den här kamerapositionen först; streamerns andra positioner ligger kvar.
        webcam_rects: [cam, ...others].slice(0, 4),
        gameplay_rect: toPixels(boxOf("game"), source.width, source.height),
        split_ratio: layout.split,
      });
      setNote({ ok: true, text: "Saved. New clips from this streamer use these boxes." });
    } catch (err) {
      setNote({ ok: false, text: err instanceof Error ? err.message : "Could not save the boxes" });
    } finally {
      setBusy(false);
    }
  }

  if (raw) {
    return <p className="text-sm text-muted-foreground">This clip is already 9:16, so the layout cannot be changed for it.</p>;
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap gap-1.5" role="group" aria-label="Layout">
        {MODES.map((m) => (
          <Button key={m.value} size="sm" variant={layout.mode === m.value ? "default" : "outline"} aria-pressed={layout.mode === m.value} onClick={() => setMode(m.value)}>
            {m.label}
          </Button>
        ))}
      </div>
      {(layout.mode === "stacked" || layout.mode === "webcam") && (
        <RangeField label="Camera height" value={layout.split} min={0.25} max={0.6} step={0.01} onChange={setSplit} />
      )}
      <div
        ref={area}
        className="relative w-full overflow-hidden rounded-lg bg-black select-none"
        style={{ aspectRatio: `${source.width} / ${source.height}` }}
        onPointerMove={move}
        onPointerUp={() => (drag.current = null)}
        onPointerCancel={() => (drag.current = null)}
      >
        <canvas ref={canvas} width={480} height={Math.round((480 * source.height) / source.width)} className="absolute inset-0 h-full w-full" aria-label="Frame from the source" />
        {boxes.map((kind) => {
          const [x, y, w, h] = boxOf(kind);
          return (
            <div
              key={kind}
              role="button"
              tabIndex={0}
              aria-label={kind === "webcam" ? "Camera box. Drag to move." : "Game box. Drag to move."}
              onPointerDown={(e) => down(e, kind, "move")}
              className={cn(
                "absolute cursor-move border-2 outline-none focus-visible:ring-2 focus-visible:ring-white",
                kind === "webcam" ? "border-brand bg-brand/10" : "border-good bg-good/10"
              )}
              style={{ left: `${x * 100}%`, top: `${y * 100}%`, width: `${w * 100}%`, height: `${h * 100}%` }}
            >
              <span className="absolute top-0.5 left-1 text-[10px] text-white">{kind === "webcam" ? "Camera" : "Game"}</span>
              <span
                aria-hidden
                onPointerDown={(e) => down(e, kind, "resize")}
                className={cn("absolute -right-1.5 -bottom-1.5 size-3 cursor-nwse-resize rounded-sm", kind === "webcam" ? "bg-brand" : "bg-good")}
              />
            </div>
          );
        })}
      </div>
      <p className="text-xs text-muted-foreground">The frame shows the video where the playhead is. Drag a box, or its corner to resize.</p>
      {(layout.mode === "stacked" || layout.mode === "webcam") && (
        <div className="space-y-2">
          <Button variant="outline" size="sm" onClick={() => void saveForStreamer()} disabled={busy}>
            {busy ? <Loader2 className="animate-spin" aria-hidden /> : <Save aria-hidden />}
            Save for this streamer
          </Button>
          {note && (
            <p role={note.ok ? "status" : "alert"} className={cn("text-sm", note.ok ? "text-good" : "text-[#fca5a5]")}>
              {note.text}
            </p>
          )}
        </div>
      )}
    </div>
  );
}
