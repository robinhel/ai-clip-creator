"use client";

import { useState } from "react";
import { Loader2, Sparkles } from "lucide-react";
import { Button } from "@/components/ui/button";
import { suggestKeywords } from "@/lib/api";
import { captionTrack, type Animation, type CaptionStyle, type CaptionTrack, type Preset, type PresetList, type Recipe, type RecipeWord } from "@/lib/recipe";
import { cn } from "@/lib/utils";
import { updateTrack } from "./editorMath";
import { withKeyword, withWordStyle } from "./effects";
import { CheckField, ColorField, NumberField, RangeField, SelectField, TextField } from "./fields";
import type { Apply, Selection } from "./types";

const ANIMATIONS: { value: Animation; label: string }[] = [
  { value: "word-highlight", label: "Highlight the active word" },
  { value: "karaoke", label: "Karaoke" },
  { value: "word-by-word", label: "Word by word" },
];

/** Undertextens spår ändrat av fn. */
export const withCaptions = (recipe: Recipe, fn: (t: CaptionTrack) => CaptionTrack) =>
  updateTrack<CaptionTrack>(recipe, captionTrack(recipe)?.id ?? "captions", fn);

/** Mallen på undertexten. Platsen ligger kvar. */
export const withPreset = (recipe: Recipe, p: Preset) =>
  withCaptions(recipe, (t) => ({ ...t, preset: p.id, animation: p.animation, words_per_page: p.words_per_page, max_lines: p.max_lines, style: p.style }));

interface Props {
  id: number;
  recipe: Recipe;
  presets: PresetList;
  selection: Selection;
  apply: Apply;
  onPreview: (preset: Preset | null) => void;
}

export function CaptionsPanel({ id, recipe, presets, selection, apply, onPreview }: Props) {
  const cap = captionTrack(recipe);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (!cap) return <p className="text-sm text-muted-foreground">The clip has no captions track.</p>;
  const st = cap.style;
  const set = (patch: Partial<CaptionTrack>, merge?: string) => apply(withCaptions(recipe, (t) => ({ ...t, ...patch })), merge);
  const setStyle = (patch: Partial<CaptionStyle>, merge?: string) => set({ style: { ...st, ...patch } }, merge);
  const word = selection?.kind === "words" && selection.indices.length === 1 ? selection.indices[0] : null;

  async function keywords() {
    setBusy(true);
    setError(null);
    try {
      const { indices } = await suggestKeywords(id);
      apply(
        withCaptions(recipe, (t) => ({
          ...t,
          words: t.words.map((w, i) => (indices.includes(i) ? withKeyword(w, t.style.active) : w)),
        }))
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not suggest keywords");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-4">
      <CheckField label="Show captions" checked={cap.enabled} onChange={(enabled) => set({ enabled })} />
      <div className="grid grid-cols-3 gap-2" onMouseLeave={() => onPreview(null)}>
        {presets.presets.map((p) => (
          <button
            key={p.id}
            type="button"
            onMouseEnter={() => onPreview(p)}
            onFocus={() => onPreview(p)}
            onBlur={() => onPreview(null)}
            onClick={() => apply(withPreset(recipe, p))}
            aria-pressed={cap.preset === p.id}
            className={cn(
              "grid h-16 place-items-center rounded-lg border border-line bg-[#111] px-1 text-center outline-none focus-visible:ring-2 focus-visible:ring-brand",
              cap.preset === p.id && "border-brand"
            )}
          >
            <span
              className="rounded px-1 text-sm font-extrabold"
              style={{
                fontFamily: p.style.font,
                color: p.style.active,
                background: p.style.box ?? undefined,
                WebkitTextStroke: `1px ${p.style.stroke}`,
                textTransform: p.style.uppercase ? "uppercase" : undefined,
              }}
            >
              {p.name}
            </span>
          </button>
        ))}
      </div>

      <div className="grid grid-cols-2 gap-3">
        <SelectField
          label="Font"
          value={st.font}
          options={presets.fonts.map((f) => ({ value: f.name, label: f.name }))}
          onChange={(font) => setStyle({ font })}
        />
        <SelectField label="Animation" value={cap.animation} options={ANIMATIONS} onChange={(animation) => set({ animation })} />
        <RangeField label="Size" value={st.size} min={0.02} max={0.15} step={0.001} onChange={(size) => setStyle({ size }, "cap-size")} />
        <RangeField label="Outline" value={st.stroke_width} min={0} max={0.02} step={0.001} onChange={(stroke_width) => setStyle({ stroke_width }, "cap-stroke")} />
        <ColorField label="Spoken" value={st.spoken} onChange={(spoken) => setStyle({ spoken }, "cap-spoken")} />
        <ColorField label="Active" value={st.active} onChange={(active) => setStyle({ active }, "cap-active")} />
        <ColorField label="Upcoming" value={st.upcoming} onChange={(upcoming) => setStyle({ upcoming }, "cap-upcoming")} />
        <ColorField label="Outline color" value={st.stroke} onChange={(stroke) => setStyle({ stroke }, "cap-strokecolor")} />
        <NumberField label="Words per page" value={cap.words_per_page} min={1} max={8} step={1} onChange={(v) => set({ words_per_page: Math.round(Math.min(Math.max(v, 1), 8)) })} />
        <SelectField
          label="Max lines"
          value={String(cap.max_lines) as "1" | "2"}
          options={[
            { value: "1", label: "1" },
            { value: "2", label: "2" },
          ]}
          onChange={(v) => set({ max_lines: Number(v) })}
        />
      </div>
      <div className="flex flex-wrap gap-x-4 gap-y-2">
        <CheckField label="Shadow" checked={st.shadow} onChange={(shadow) => setStyle({ shadow })} />
        <CheckField label="Uppercase" checked={st.uppercase} onChange={(uppercase) => setStyle({ uppercase })} />
        <CheckField label="Box behind the active word" checked={st.box !== null} onChange={(on) => setStyle({ box: on ? st.active : null })} />
      </div>
      {st.box !== null && <ColorField label="Box color" value={st.box} onChange={(box) => setStyle({ box }, "cap-box")} />}

      <div className="space-y-2 border-t border-line pt-3">
        <Button variant="outline" size="sm" onClick={() => void keywords()} disabled={busy}>
          {busy ? <Loader2 className="animate-spin" aria-hidden /> : <Sparkles aria-hidden />}
          Suggest keywords
        </Button>
        <p className="text-xs text-muted-foreground">Claude picks the key words and colors them with the active color. Costs a little budget.</p>
        {error && (
          <p role="alert" className="text-sm text-[#fca5a5]">
            {error}
          </p>
        )}
      </div>

      <div className="border-t border-line pt-3">
        {word !== null && cap.words[word] ? (
          <WordFields recipe={recipe} index={word} apply={apply} />
        ) : (
          <p className="text-xs text-muted-foreground">Select one word in Transcript to give it its own color and size, or to fix its text.</p>
        )}
      </div>
    </div>
  );
}

/** Ett ords text, egen färg och storlek. */
export function WordFields({ recipe, index, apply }: { recipe: Recipe; index: number; apply: Apply }) {
  const cap = captionTrack(recipe)!;
  const w = cap.words[index];
  const setWord = (fn: (w: RecipeWord) => RecipeWord, merge?: string) =>
    apply(withCaptions(recipe, (t) => ({ ...t, words: t.words.map((x, i) => (i === index ? fn(x) : x)) })), merge);
  return (
    <div className="space-y-3">
      <h3 className="text-sm font-medium">Word</h3>
      <TextField label="Text" value={w.text} maxLength={40} onChange={(text) => setWord((x) => ({ ...x, text }), `word-text-${index}`)} />
      <div className="grid grid-cols-2 gap-3">
        <ColorField label="Own color" value={w.style?.color ?? cap.style.spoken} onChange={(color) => setWord((x) => withWordStyle(x, { color }), `word-color-${index}`)} />
        <RangeField
          label="Size"
          value={w.style?.scale ?? 1}
          min={0.5}
          max={2}
          step={0.05}
          onChange={(scale) => setWord((x) => withWordStyle(x, { scale }), `word-scale-${index}`)}
        />
      </div>
      {w.style && (
        <Button variant="ghost" size="sm" onClick={() => setWord(({ style: _style, ...x }) => x)}>
          Reset the word style
        </Button>
      )}
    </div>
  );
}
