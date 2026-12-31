"use client";

import { memo, useCallback, useRef, useState, type RefObject } from "react";
import { Loader2, Plus, Save, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { api, listEditing } from "@/lib/api";
import { MAX_KEYFRAMES, removeKeyframe, setKeyframe, valueAt, type Box, type Ease, type Layout, type LayoutKeyframe, type Recipe } from "@/lib/recipe";
import { cn } from "@/lib/utils";
import { BackgroundPicker } from "./BackgroundPicker";
import { useCanvasLoop } from "./drawLayout";
import { clamp, defaultGame, fitBox, fmtTime, gameAspect, panelAspect, tallBox, toPixels, zoomView } from "./editorMath";
import { ownZoom } from "./effects";
import { RangeField, SelectField } from "./fields";
import { withMode, type LayoutContext } from "./layoutChange";
import type { Apply, Backgrounds } from "./types";

const MODES: { value: Layout["mode"]; label: string }[] = [
  { value: "stacked", label: "Camera on top" },
  { value: "center", label: "Center" },
  { value: "webcam", label: "Webcam" },
  { value: "fit", label: "Whole frame" },
  { value: "zoom", label: "Zoom" },
  { value: "face", label: "Follow face" },
  { value: "square", label: "Square 1:1" },
  { value: "split", label: "Split screen" },
];

const EASES: { value: Ease; label: string }[] = [
  { value: "linear", label: "Linear" },
  { value: "in", label: "Ease in" },
  { value: "out", label: "Ease out" },
  { value: "in-out", label: "Ease in and out" },
];
const NO_ZOOM = { zoom: 1, x: 0.5, y: 0.5 };
const round3 = (v: number) => Math.round(v * 1000) / 1000;

type Kind = "webcam" | "game";
type Drag = { kind: Kind; op: "move" | "resize"; px: number; py: number; start: Box; key: string };

const DEFAULT_WEBCAM: Box = [0.72, 0.68, 0.24, 0.3];

interface Props {
  recipe: Recipe;
  apply: Apply;
  video: RefObject<HTMLVideoElement | null>;
  /** Spelhuvudet i receptets tid, där nya zoom-nyckelbilder hamnar. */
  rel: number;
  backgrounds: Backgrounds;
  context: LayoutContext;
}

/** Läget och rutorna på en bild ur källan. Rutorna har panelens form, så att bilden inte dras ut. */
export function LayoutPanel({ recipe, apply, video, rel, backgrounds, context }: Props) {
  const { layout, source } = recipe;
  const area = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const drag = useRef<Drag | null>(null);
  const drags = useRef(0);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<{ ok: boolean; text: string } | null>(null);
  const split = layout.mode === "split";
  const alone = layout.mode === "webcam"; // bara kameran, i hela 9:16
  const boxes = layout.mode === "stacked" ? (["webcam", "game"] as const) : alone ? (["webcam"] as const) : layout.mode === "zoom" || split ? (["game"] as const) : [];
  const aspect = (kind: Kind) => (kind === "game" ? gameAspect(layout.mode, layout.split) : alone ? 1080 / 1920 : panelAspect(kind, layout.split));
  const boxOf = (kind: Kind): Box =>
    kind === "game"
      ? (layout.game ?? defaultGame(layout.mode, layout.split, source.width, source.height))
      : alone
        ? tallBox(layout.webcam, source.width, source.height)
        : (layout.webcam ?? fitBox(DEFAULT_WEBCAM, aspect(kind), source.width, source.height));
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
    const next = withMode(recipe, mode, context);
    if (next !== recipe) apply(next);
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
    return (
      <div className="space-y-4">
        <p className="text-sm text-muted-foreground">This clip is already 9:16, so the layout cannot be changed for it.</p>
        {split && <BackgroundPicker recipe={recipe} apply={apply} backgrounds={backgrounds} />}
      </div>
    );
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
      {layout.mode === "stacked" && (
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
              aria-label={kind === "webcam" ? "Camera box. Drag to move." : `${split ? "Clip" : "Game"} box. Drag to move.`}
              onPointerDown={(e) => down(e, kind, "move")}
              className={cn(
                "absolute cursor-move border-2 outline-none focus-visible:ring-2 focus-visible:ring-white",
                kind === "webcam" ? "border-brand bg-brand/10" : "border-good bg-good/10"
              )}
              style={{ left: `${x * 100}%`, top: `${y * 100}%`, width: `${w * 100}%`, height: `${h * 100}%` }}
            >
              <span className="absolute top-0.5 left-1 text-[10px] text-white">{kind === "webcam" ? "Camera" : split ? "Clip" : "Game"}</span>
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
      {split && <BackgroundPicker recipe={recipe} apply={apply} backgrounds={backgrounds} />}
      {layout.mode === "face" && (
        <p className="text-xs text-muted-foreground">The crop follows the face it finds. With no face it stays in the center.</p>
      )}
      <ZoomKeyframes recipe={recipe} apply={apply} rel={rel} />
      {layout.mode === "stacked" && (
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

/** Zoom och panorering över hela bilden med nyckelbilder. Fälten ändrar nyckelbilden vid spelhuvudet, eller lägger en där. */
function ZoomKeyframes({ recipe, apply, rel }: { recipe: Recipe; apply: Apply; rel: number }) {
  const list = recipe.layout.keyframes ?? [];
  const now = zoomView(valueAt(list, NO_ZOOM, rel));
  const set = (keyframes: LayoutKeyframe[], merge?: string) => apply({ ...recipe, layout: { ...recipe.layout, keyframes: ownZoom(list, keyframes) } }, merge);
  const old = list.find((k) => Math.abs(k.t - rel) < 1e-3);
  const change = (patch: Partial<LayoutKeyframe>, merge: string) =>
    set(setKeyframe(list, { ...(old ?? { t: round3(rel), ease: "linear", ...now }), ...patch }), `${merge}-${round3(rel)}`);
  return (
    <div className="space-y-2 border-t border-line pt-3">
      <div className="flex items-center justify-between">
        <h3 className="text-sm font-medium">Zoom and pan</h3>
        <Button size="sm" variant="outline" disabled={list.length >= MAX_KEYFRAMES} onClick={() => change({}, "zoom-add")} title="Add a zoom keyframe at the playhead">
          <Plus aria-hidden /> Add at {fmtTime(rel)}
        </Button>
      </div>
      <RangeField label="Zoom" value={now.zoom} min={1} max={4} step={0.05} onChange={(zoom) => change({ zoom }, "zoom")} />
      <div className="grid grid-cols-2 gap-2">
        <RangeField label="Center X" value={now.x} min={0} max={1} step={0.01} onChange={(x) => change({ x }, "zoom-x")} />
        <RangeField label="Center Y" value={now.y} min={0} max={1} step={0.01} onChange={(y) => change({ y }, "zoom-y")} />
      </div>
      {list.length === 0 && <p className="text-xs text-muted-foreground">Change the zoom to add a keyframe at the playhead.</p>}
      <ZoomList recipe={recipe} apply={apply} />
    </div>
  );
}

/** Nyckelbilderna i en lista. memo: med effekter är de upp till 200, och panelen ritas om för varje bildruta. */
const ZoomList = memo(function ZoomList({ recipe, apply }: { recipe: Recipe; apply: Apply }) {
  const list = recipe.layout.keyframes ?? [];
  const set = (keyframes: LayoutKeyframe[]) => apply({ ...recipe, layout: { ...recipe.layout, keyframes: ownZoom(list, keyframes) } });
  return (
    <ul className="space-y-1">
      {list.map((k) => (
        <li key={k.t} className="flex items-end gap-2">
          <span className="w-24 pb-2 text-xs tabular-nums">
            {fmtTime(k.t)} · {(k.zoom ?? 1).toFixed(2)}x
          </span>
          <div className="flex-1">
            <SelectField label="Curve" value={k.ease ?? "linear"} options={EASES} onChange={(e) => set(list.map((x) => (x === k ? { ...x, ease: e } : x)))} />
          </div>
          <Button size="icon-sm" variant="ghost" aria-label={`Remove the zoom keyframe at ${fmtTime(k.t)}`} onClick={() => set(removeKeyframe(list, k.t))}>
            <Trash2 aria-hidden />
          </Button>
        </li>
      ))}
    </ul>
  );
});
