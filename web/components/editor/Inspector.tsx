"use client";

import { AlertTriangle, CheckCircle2, XCircle } from "lucide-react";
import { captionTrack, clipDuration, type PresetList, type Recipe, type Rule, type RuleCheck, type TextTrack } from "@/lib/recipe";
import { cn } from "@/lib/utils";
import { WordFields } from "./CaptionsPanel";
import { clamp, place, TEXT_STYLE, TEXT_TRANSFORM, updateTrack } from "./editorMath";
import { ColorField, NumberField, RangeField, SelectField, TextField } from "./fields";
import type { Apply, Selection } from "./types";

interface Props {
  recipe: Recipe;
  presets: PresetList;
  selection: Selection;
  apply: Apply;
}

/** Höger panel: inställningar för det som är markerat. */
export function Inspector({ recipe, presets, selection, apply }: Props) {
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
          <NumberField label="X" value={cap.position.x} min={0} max={1} step={0.01} onChange={(x) => apply(place(recipe, cap.id, { x }), "cap-x")} />
          <NumberField label="Y" value={cap.position.y} min={0} max={1} step={0.01} onChange={(y) => apply(place(recipe, cap.id, { y }), "cap-y")} />
        </div>
        <RangeField label="Size" value={cap.style.size} min={0.02} max={0.15} step={0.001} onChange={(scale) => apply(place(recipe, cap.id, { scale }), "cap-size")} />
        <p className="text-xs text-muted-foreground">Style and colors are in the Captions tab.</p>
      </div>
    );
  }
  if (track?.type === "text" && !track.role) return <TextFields recipe={recipe} track={track} presets={presets} apply={apply} />;
  if (track?.type === "text" || track?.type === "image") {
    return <p className="text-sm text-muted-foreground">The campaign places this layer. Change or remove it in the Text tab.</p>;
  }
  return <p className="text-sm text-muted-foreground">Select captions, a text layer or a word to change it.</p>;
}

function TextFields({ recipe, track, presets, apply }: { recipe: Recipe; track: TextTrack; presets: PresetList; apply: Apply }) {
  const tf = track.transform ?? TEXT_TRANSFORM;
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
        <NumberField label="X" value={tf.x} min={0} max={1} step={0.01} onChange={(x) => apply(place(recipe, track.id, { x }), key("x"))} />
        <NumberField label="Y" value={tf.y} min={0} max={1} step={0.01} onChange={(y) => apply(place(recipe, track.id, { y }), key("y"))} />
        <RangeField label="Scale" value={tf.scale} min={0.3} max={4} step={0.05} onChange={(scale) => apply(place(recipe, track.id, { scale }), key("scale"))} />
        <RangeField label="Rotate" value={tf.rotate} min={-45} max={45} step={1} onChange={(rotate) => set({ transform: { ...tf, rotate } }, key("rotate"))} />
        <SelectField label="Font" value={st.font} options={presets.fonts.map((f) => ({ value: f.name, label: f.name }))} onChange={(font) => setStyle({ font })} />
        <RangeField label="Size" value={st.size} min={0.02} max={0.15} step={0.001} onChange={(size) => setStyle({ size }, key("size"))} />
        <ColorField label="Color" value={st.color} onChange={(color) => setStyle({ color }, key("color"))} />
        <ColorField label="Outline" value={st.stroke} onChange={(stroke) => setStyle({ stroke }, key("stroke"))} />
      </div>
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

/** Regelpanelen: rött eller grönt. Klick på en röd regel markerar det den gäller. */
export function RulesPanel({ check, onPick }: { check: RuleCheck; onPick: (rule: Rule) => void }) {
  return (
    <ul className="space-y-1" aria-label="Rules">
      {check.rules.map((rule, i) => {
        const red = rule.level === "red";
        const Icon = red ? XCircle : CheckCircle2;
        return (
          <li key={`${rule.id}-${i}`}>
            <button
              type="button"
              disabled={!red || !rule.target}
              onClick={() => onPick(rule)}
              className={cn(
                "flex w-full items-start gap-2 rounded-lg px-2 py-1.5 text-left text-sm outline-none focus-visible:ring-2 focus-visible:ring-brand",
                red ? "bg-[#2a1212] text-[#fca5a5] enabled:hover:bg-[#3a1818]" : "text-muted-foreground"
              )}
            >
              <Icon className={cn("mt-0.5 size-4 shrink-0", red ? "text-bad" : "text-good")} aria-hidden />
              <span>
                <span className="sr-only">{red ? "Red: " : "Green: "}</span>
                {rule.text}
              </span>
            </button>
          </li>
        );
      })}
    </ul>
  );
}
