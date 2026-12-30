"use client";

import { useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, Plus, Trash2, XCircle } from "lucide-react";
import { Button } from "@/components/ui/button";
import { listMedia, mediaUrl } from "@/lib/api";
import {
  captionTrack,
  clipDuration,
  MAX_KEYFRAMES,
  removeKeyframe,
  setKeyframe,
  valueAt,
  type Ease,
  swapChoices,
  swapMedia,
  type Keyframe,
  type MediaFile,
  type MediaTrack,
  type PresetList,
  type Recipe,
  type Rule,
  type RuleCheck,
  type TextTrack,
  type Track,
  type Transition,
} from "@/lib/recipe";
import { cn } from "@/lib/utils";
import { WordFields } from "./CaptionsPanel";
import { clamp, fmtTime, keyframesOf, placeAt, placeOf, TEXT_STYLE, TEXT_TRANSFORM, updateTrack, withKeyframes } from "./editorMath";
import { ownCut } from "./effects";
import { ColorField, NumberField, RangeField, SelectField, TextField } from "./fields";
import type { Apply, Selection } from "./types";

interface Props {
  recipe: Recipe;
  presets: PresetList;
  selection: Selection;
  apply: Apply;
  /** Spelhuvudet i receptets tid, där nya nyckelbilder hamnar. */
  rel: number;
}

const EASES: { value: Ease; label: string }[] = [
  { value: "linear", label: "Linear" },
  { value: "in", label: "Ease in" },
  { value: "out", label: "Ease out" },
  { value: "in-out", label: "Ease in and out" },
];
const TRANSITIONS: { value: Transition; label: string }[] = [
  { value: "none", label: "None" },
  { value: "fade", label: "Fade through black" },
  { value: "flash", label: "White flash" },
];
const round3 = (v: number) => Math.round(v * 1000) / 1000;

/** Höger panel: inställningar för det som är markerat. */
export function Inspector({ recipe, presets, selection, apply, rel }: Props) {
  if (selection?.kind === "cut") {
    const cut = recipe.cuts[selection.index];
    if (!cut) return <p className="text-sm text-muted-foreground">Select a cut on the timeline to change its transition.</p>;
    const setTransition = (transition: Transition) =>
      apply({ ...recipe, cuts: recipe.cuts.map((c, i) => (i === selection.index ? ownCut(c, transition) : c)) });
    return (
      <div className="space-y-3">
        <h3 className="text-sm font-medium">Cut at {fmtTime(cut.start)}</h3>
        <SelectField label="Transition" value={cut.transition ?? "none"} options={TRANSITIONS} onChange={setTransition} />
        <p className="text-xs text-muted-foreground">The transition does not change the length of the clip.</p>
      </div>
    );
  }
  if (selection?.kind === "words") {
    if (selection.indices.length !== 1) {
      return <p className="text-sm text-muted-foreground">{selection.indices.length} words selected. Press Delete to remove them.</p>;
    }
    return <WordFields recipe={recipe} index={selection.indices[0]} apply={apply} />;
  }
  const track = selection?.kind === "track" ? recipe.tracks.find((tr) => tr.id === selection.id) : undefined;
  const cap = captionTrack(recipe);
  if (track?.type === "captions" && cap) {
    return (
      <div className="space-y-3">
        <h3 className="text-sm font-medium">Captions</h3>
        <div className="grid grid-cols-2 gap-2">
          <NumberField label="X" value={cap.position.x} min={0} max={1} step={0.01} onChange={(x) => apply(placeAt(recipe, cap.id, { x }, rel), "cap-x")} />
          <NumberField label="Y" value={cap.position.y} min={0} max={1} step={0.01} onChange={(y) => apply(placeAt(recipe, cap.id, { y }, rel), "cap-y")} />
        </div>
        <RangeField label="Size" value={cap.style.size} min={0.02} max={0.15} step={0.001} onChange={(scale) => apply(placeAt(recipe, cap.id, { scale }, rel), "cap-size")} />
        <Keyframes recipe={recipe} track={cap} rel={rel} apply={apply} />
        <p className="text-xs text-muted-foreground">Style and colors are in the Captions tab.</p>
      </div>
    );
  }
  if (track?.type === "text" && !track.role) return <TextFields recipe={recipe} track={track} presets={presets} apply={apply} rel={rel} />;
  if (track?.type === "media") return <MediaFields recipe={recipe} track={track} apply={apply} rel={rel} />;
  if (track?.type === "music" || track?.type === "sfx") {
    return <p className="text-sm text-muted-foreground">Change the volume and timing in the Music tab. Drag it on the timeline to move it.</p>;
  }
  if (track?.type === "text" || track?.type === "image") {
    return <p className="text-sm text-muted-foreground">The campaign places this layer. Change or remove it in the Text tab.</p>;
  }
  return <p className="text-sm text-muted-foreground">Select captions, a text layer or a word to change it.</p>;
}

/** Ett värde vid spelhuvudet: med nyckelbilder ändras (eller läggs) nyckelbilden där, annars spårets transform. */
function setValue(recipe: Recipe, track: TextTrack | MediaTrack, rel: number, patch: Partial<Keyframe>): Recipe {
  const list = keyframesOf(track) ?? [];
  const tf = { opacity: 1, ...(track.transform ?? TEXT_TRANSFORM) };
  if (!list.length) return updateTrack<Track>(recipe, track.id, (tr) => ({ ...tr, transform: { ...tf, ...patch } }) as Track);
  const old = list.find((k) => Math.abs(k.t - rel) < 1e-3) ?? { t: round3(rel), ...valueAt(list, tf, rel) };
  return withKeyframes(recipe, track.id, setKeyframe(list, { ...old, ...patch }));
}

/** Nyckelbilderna för spåret: lägg till vid spelhuvudet, välj kurva, ta bort. */
function Keyframes({ recipe, track, rel, apply }: { recipe: Recipe; track: Track; rel: number; apply: Apply }) {
  const list = keyframesOf(track) ?? [];
  const at = placeOf(track);
  if (!at) return null;
  const caption = track.type === "captions";
  const tf = track.type === "text" || track.type === "media" ? { opacity: 1, ...(track.transform ?? TEXT_TRANSFORM) } : null;
  const base = tf ?? { x: at.x, y: at.y, scale: 1, opacity: 1 };
  const set = (next: Keyframe[]) => apply(withKeyframes(recipe, track.id, next));
  function add() {
    const now = valueAt(list, base, rel) as Record<string, number>;
    const kf: Keyframe = { t: round3(rel), ease: "linear" };
    for (const key of caption ? ["x", "y", "scale", "opacity"] : ["x", "y", "scale", "rotate", "opacity"]) {
      if (typeof now[key] === "number") (kf as unknown as Record<string, number>)[key] = round3(now[key]);
    }
    set(setKeyframe(list, kf));
  }
  return (
    <div className="space-y-2 border-t border-line pt-3">
      <div className="flex items-center justify-between">
        <h4 className="text-sm font-medium">Keyframes</h4>
        <Button size="sm" variant="outline" onClick={add} disabled={list.length >= MAX_KEYFRAMES} title="Add a keyframe at the playhead">
          <Plus aria-hidden /> Add at {fmtTime(rel)}
        </Button>
      </div>
      {list.length === 0 && <p className="text-xs text-muted-foreground">No keyframes. Add one to animate position, size and opacity.</p>}
      {list.length > 0 && <p className="text-xs text-muted-foreground">Moving the layer changes the keyframe at the playhead, or adds one there.</p>}
      <ul className="space-y-1">
        {list.map((k) => (
          <li key={k.t} className="flex items-end gap-2">
            <span className="w-14 pb-2 text-xs tabular-nums">{fmtTime(k.t)}</span>
            <div className="flex-1">
              <SelectField label="Curve" value={k.ease ?? "linear"} options={EASES} onChange={(e) => set(list.map((x) => (x === k ? { ...x, ease: e } : x)))} />
            </div>
            <Button size="icon-sm" variant="ghost" aria-label={`Remove the keyframe at ${fmtTime(k.t)}`} onClick={() => set(removeKeyframe(list, k.t))}>
              <Trash2 aria-hidden />
            </Button>
          </li>
        ))}
      </ul>
    </div>
  );
}

function MediaFields({ recipe, track, apply, rel }: { recipe: Recipe; track: MediaTrack; apply: Apply; rel: number }) {
  const duration = clipDuration(recipe);
  const now = valueAt(track.keyframes, { opacity: 1, ...track.transform }, rel);
  const key = (k: string) => `${k}-${track.id}`;
  const set = (patch: Partial<MediaTrack>, merge?: string) => apply(updateTrack<MediaTrack>(recipe, track.id, (tr) => ({ ...tr, ...patch })), merge);
  return (
    <div className="space-y-3">
      <h3 className="text-sm font-medium">{track.kind === "video" ? "Video" : "Image"}: {track.src.split("/").at(-1)}</h3>
      <div className="grid grid-cols-2 gap-2">
        <NumberField label="Start (s)" value={track.start} min={0} onChange={(v) => set({ start: clamp(v, 0, (track.end ?? duration) - 0.1) }, key("start"))} />
        <NumberField label="End (s)" value={track.end ?? duration} min={0} onChange={(v) => set({ end: clamp(v, track.start + 0.1, duration) }, key("end"))} />
        <NumberField label="X" value={now.x} min={0} max={1} step={0.01} onChange={(x) => apply(placeAt(recipe, track.id, { x }, rel), key("x"))} />
        <NumberField label="Y" value={now.y} min={0} max={1} step={0.01} onChange={(y) => apply(placeAt(recipe, track.id, { y }, rel), key("y"))} />
        <RangeField label="Scale" value={now.scale} min={0.05} max={4} step={0.05} onChange={(scale) => apply(placeAt(recipe, track.id, { scale }, rel), key("scale"))} />
        <RangeField label="Rotate" value={now.rotate} min={-45} max={45} step={1} onChange={(rotate) => apply(setValue(recipe, track, rel, { rotate }), key("rotate"))} />
        <RangeField label="Opacity" value={now.opacity} min={0} max={1} step={0.05} onChange={(opacity) => apply(setValue(recipe, track, rel, { opacity }), key("opacity"))} />
      </div>
      <Keyframes recipe={recipe} track={track} rel={rel} apply={apply} />
      {track.group === "montage" && <SwapMedia clipId={recipe.clip_id} tracks={recipe.tracks} track={track} onPick={(file) => apply(updateTrack<MediaTrack>(recipe, track.id, (tr) => swapMedia(tr, file)))} />}
    </div>
  );
}

/** Byt bild: filerna i klippets mediamapp. Ett klick byter bilden och behåller tiderna. */
function SwapMedia({ clipId, tracks, track, onPick }: { clipId: number; tracks: Track[]; track: MediaTrack; onPick: (file: MediaFile) => void }) {
  const [files, setFiles] = useState<MediaFile[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    listMedia(clipId)
      .then(setFiles)
      .catch((err: unknown) => setError(err instanceof Error ? err.message : "Could not load the files"));
  }, [clipId]);
  return (
    <div className="space-y-2">
      <h4 className="text-xs font-medium">Replace image</h4>
      {error && <p role="alert" className="text-xs text-[#fca5a5]">{error}</p>}
      {files === null && !error && <p className="text-xs text-muted-foreground">Loading…</p>}
      <div className="grid grid-cols-3 gap-1.5">
        {files && swapChoices(files, tracks, track).map((file) => (
          <button
            key={file.src}
            type="button"
            title={file.src.split("/").pop()}
            aria-label={`Use ${file.src.split("/").pop()}`}
            aria-pressed={file.src === track.src}
            onClick={() => onPick(file)}
            className={cn("overflow-hidden rounded border border-line hover:border-brand focus-visible:ring-2 focus-visible:ring-brand", file.src === track.src && "border-brand")}
          >
            {file.kind === "video" ? (
              <video src={mediaUrl(file.src)} muted preload="metadata" className="aspect-square w-full bg-black object-cover" />
            ) : (
              // eslint-disable-next-line @next/next/no-img-element -- filen kommer via proxyn, inte next/image
              <img src={mediaUrl(file.src)} alt="" className="aspect-square w-full bg-black object-cover" />
            )}
          </button>
        ))}
      </div>
    </div>
  );
}

function TextFields({ recipe, track, presets, apply, rel }: { recipe: Recipe; track: TextTrack; presets: PresetList; apply: Apply; rel: number }) {
  const tf = valueAt(track.keyframes, { opacity: 1, ...(track.transform ?? TEXT_TRANSFORM) }, rel);
  const st = track.style ?? TEXT_STYLE;
  const duration = clipDuration(recipe);
  const set = (patch: Partial<TextTrack>, merge?: string) => apply(updateTrack<TextTrack>(recipe, track.id, (tr) => ({ ...tr, ...patch })), merge);
  const setStyle = (patch: Partial<typeof st>, merge?: string) => set({ style: { ...st, ...patch } }, merge);
  const key = (k: string) => `${k}-${track.id}`;
  return (
    <div className="space-y-3">
      <h3 className="text-sm font-medium">Text layer</h3>
      <TextField label="Text" value={track.text} onChange={(text) => set({ text }, key("text"))} />
      <div className="grid grid-cols-2 gap-2">
        <NumberField label="Start (s)" value={track.start ?? 0} min={0} onChange={(v) => set({ start: clamp(v, 0, (track.end ?? duration) - 0.1) }, key("start"))} />
        <NumberField label="End (s)" value={track.end ?? duration} min={0} onChange={(v) => set({ end: clamp(v, (track.start ?? 0) + 0.1, duration) }, key("end"))} />
        <NumberField label="X" value={tf.x} min={0} max={1} step={0.01} onChange={(x) => apply(placeAt(recipe, track.id, { x }, rel), key("x"))} />
        <NumberField label="Y" value={tf.y} min={0} max={1} step={0.01} onChange={(y) => apply(placeAt(recipe, track.id, { y }, rel), key("y"))} />
        <RangeField label="Scale" value={tf.scale} min={0.3} max={4} step={0.05} onChange={(scale) => apply(placeAt(recipe, track.id, { scale }, rel), key("scale"))} />
        <RangeField label="Rotate" value={tf.rotate} min={-45} max={45} step={1} onChange={(rotate) => apply(setValue(recipe, track, rel, { rotate }), key("rotate"))} />
        <RangeField label="Opacity" value={tf.opacity} min={0} max={1} step={0.05} onChange={(opacity) => apply(setValue(recipe, track, rel, { opacity }), key("opacity"))} />
        <SelectField label="Font" value={st.font} options={presets.fonts.map((f) => ({ value: f.name, label: f.name }))} onChange={(font) => setStyle({ font })} />
        <RangeField label="Size" value={st.size} min={0.02} max={0.15} step={0.001} onChange={(size) => setStyle({ size }, key("size"))} />
        <ColorField label="Color" value={st.color} onChange={(color) => setStyle({ color }, key("color"))} />
        <ColorField label="Outline" value={st.stroke} onChange={(stroke) => setStyle({ stroke }, key("stroke"))} />
      </div>
      <Keyframes recipe={recipe} track={track} rel={rel} apply={apply} />
    </div>
  );
}

/** Gula råd under reglerna. De stoppar aldrig Done. */
export function AdvicePanel({ advice }: { advice: string[] }) {
  if (!advice.length) return null;
  return (
    <ul className="mt-2 space-y-1" aria-label="Advice">
      {advice.map((text, i) => (
        <li key={i} className="flex items-start gap-2 rounded-lg px-2 py-1.5 text-sm text-warn">
          <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden />
          <span>
            <span className="sr-only">Advice: </span>
            {text}
          </span>
        </li>
      ))}
    </ul>
  );
}

/** Regelpanelen: rött, gult (varning) eller grönt. Klick på en röd eller gul regel markerar det den gäller. */
export function RulesPanel({ check, onPick }: { check: RuleCheck; onPick: (rule: Rule) => void }) {
  return (
    <ul className="space-y-1" aria-label="Rules">
      {check.rules.map((rule, i) => {
        const red = rule.level === "red";
        const yellow = rule.level === "yellow";
        const Icon = red ? XCircle : yellow ? AlertTriangle : CheckCircle2;
        return (
          <li key={`${rule.id}-${i}`}>
            <button
              type="button"
              disabled={rule.level === "green" || !rule.target}
              onClick={() => onPick(rule)}
              className={cn(
                "flex w-full items-start gap-2 rounded-lg px-2 py-1.5 text-left text-sm outline-none focus-visible:ring-2 focus-visible:ring-brand",
                red ? "bg-[#2a1212] text-[#fca5a5] enabled:hover:bg-[#3a1818]" : yellow ? "bg-[#1b160b] text-warn" : "text-muted-foreground"
              )}
            >
              <Icon className={cn("mt-0.5 size-4 shrink-0", red ? "text-bad" : yellow ? "text-warn" : "text-good")} aria-hidden />
              <span>
                <span className="sr-only">{red ? "Red: " : yellow ? "Warning: " : "Green: "}</span>
                {rule.text}
              </span>
            </button>
          </li>
        );
      })}
    </ul>
  );
}
