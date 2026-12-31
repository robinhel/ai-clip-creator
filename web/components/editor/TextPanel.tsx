"use client";

import { memo, useState } from "react";
import { Loader2, Plus, RotateCcw, Sparkles, Trash2 } from "lucide-react";
import { Problems } from "@/components/LiveWatch";
import { Button } from "@/components/ui/button";
import { suggestHeadlines } from "@/lib/api";
import { HEADLINE_MAX } from "@/lib/headline";
import { clipDuration, type Recipe, type TextAnimation, type TextTrack, type Track } from "@/lib/recipe";
import { cn } from "@/lib/utils";
import { clamp, TEXT_STYLE, TEXT_TRANSFORM, updateTrack } from "./editorMath";
import { NumberField, TextField } from "./fields";
import { TRACKS_MAX } from "./panelMath";
import { headlineCount, SEAM_HEADLINE } from "./seam";
import type { Apply, Selection } from "./types";

interface Props {
  id: number;
  recipe: Recipe;
  /** Spelhuvudet i receptets tid. En funktion, så att panelen inte ritas om för varje bildruta. */
  rel: () => number;
  /** Kampanjtexten och overlayen som de var när editorn öppnades, så att de går att lägga tillbaka. */
  originals: Track[];
  selection: Selection;
  onSelect: (sel: Selection) => void;
  apply: Apply;
  /** false: kampanjen visar inte rubriken i bilden (hook_text). */
  headlineShown: boolean;
}

export const TextPanel = memo(function TextPanel({ id, recipe, rel, originals, selection, onSelect, apply, headlineShown }: Props) {
  const [ideas, setIdeas] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [warning, setWarning] = useState<string | null>(null);
  const texts = recipe.tracks.filter((tr): tr is TextTrack => tr.type === "text");
  const headline = texts.find((tr) => tr.role === "headline");
  const free = texts.filter((tr) => !tr.role);
  const duration = clipDuration(recipe);
  const sel = selection?.kind === "track" ? selection.id : null;

  const setText = (trackId: string, text: string, merge?: string) => apply(updateTrack<TextTrack>(recipe, trackId, (tr) => ({ ...tr, text })), merge);

  async function suggest() {
    setBusy(true);
    setError(null);
    setWarning(null);
    try {
      const answer = await suggestHeadlines(id);
      setIdeas(answer.suggestions);
      setWarning(answer.warning ?? null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not suggest headlines");
    } finally {
      setBusy(false);
    }
  }

  function add() {
    const n = Math.max(0, ...recipe.tracks.map((tr) => Number(/^t(\d+)$/.exec(tr.id)?.[1] ?? 0))) + 1;
    const start = clamp(rel(), 0, Math.max(0, duration - 0.5));
    const track: TextTrack = {
      id: `t${n}`,
      type: "text",
      text: "Text",
      start,
      end: Math.min(duration, start + 3),
      transform: { ...TEXT_TRANSFORM },
      style: { ...TEXT_STYLE },
    };
    apply({ ...recipe, tracks: [...recipe.tracks, track] });
    onSelect({ kind: "track", id: track.id });
  }

  return (
    <div className="space-y-5">
      <section className="space-y-2">
        <h3 className="text-sm font-medium">Headline</h3>
        {!headlineShown && <p className="text-xs text-muted-foreground">This campaign does not show the headline in the frame.</p>}
        {headline ? (
          <HeadlineField text={headline.text} split={recipe.layout.mode === "split"} onChange={(text) => setText(headline.id, text, "headline-text")} />
        ) : (
          <p className="text-xs text-muted-foreground">The clip has no headline.</p>
        )}
        <Button variant="outline" size="sm" onClick={() => void suggest()} disabled={busy || !headline}>
          {busy ? <Loader2 className="animate-spin" aria-hidden /> : <Sparkles aria-hidden />}
          Suggest headlines
        </Button>
        {error && (
          <p role="alert" className="text-sm text-[#fca5a5]">
            {error}
          </p>
        )}
        <Problems warning={warning} error={null} />
        {headline &&
          ideas.map((idea) => (
            <button
              key={idea}
              type="button"
              onClick={() => setText(headline.id, idea)}
              className="block w-full rounded-lg border border-line px-2 py-1.5 text-left text-sm outline-none hover:border-brand focus-visible:ring-2 focus-visible:ring-brand"
            >
              {idea}
            </button>
          ))}
      </section>

      <section className="space-y-2">
        <div className="flex items-center justify-between">
          <h3 className="text-sm font-medium">Text layers</h3>
          <Button variant="outline" size="sm" onClick={add} disabled={recipe.tracks.length >= TRACKS_MAX}>
            <Plus aria-hidden /> Add text
          </Button>
        </div>
        {!free.length && <p className="text-xs text-muted-foreground">No text layers. Double-click a layer in the frame to type in it.</p>}
        {free.map((tr) => (
          <div
            key={tr.id}
            className={cn("space-y-2 rounded-lg border border-line p-2", sel === tr.id && "border-brand")}
            onFocusCapture={() => onSelect({ kind: "track", id: tr.id })}
          >
            <div className="flex items-end gap-2">
              <TextField label="Text" value={tr.text} onChange={(text) => setText(tr.id, text, `text-${tr.id}`)} />
              <Button
                variant="ghost"
                size="icon"
                aria-label={`Remove the text layer ${tr.text}`}
                onClick={() => apply({ ...recipe, tracks: recipe.tracks.filter((x) => x.id !== tr.id) })}
              >
                <Trash2 aria-hidden />
              </Button>
            </div>
            <div className="grid grid-cols-2 gap-2">
              <NumberField
                label="Start (s)"
                value={tr.start ?? 0}
                min={0}
                onChange={(v) => apply(updateTrack<TextTrack>(recipe, tr.id, (x) => ({ ...x, start: clamp(v, 0, (x.end ?? duration) - 0.1) })), `start-${tr.id}`)}
              />
              <NumberField
                label="End (s)"
                value={tr.end ?? duration}
                min={0}
                onChange={(v) => apply(updateTrack<TextTrack>(recipe, tr.id, (x) => ({ ...x, end: clamp(v, (x.start ?? 0) + 0.1, duration) })), `end-${tr.id}`)}
              />
            </div>
            <AnimationFields
              value={tr.animation}
              onChange={(animation, merge) => apply(updateTrack<TextTrack>(recipe, tr.id, (x) => ({ ...x, animation })), merge && `${merge}-${tr.id}`)}
            />
          </div>
        ))}
      </section>

      <section className="space-y-2">
        <h3 className="text-sm font-medium">Campaign</h3>
        {originals.map((orig) => {
          const now = recipe.tracks.find((tr) => tr.id === orig.id);
          const name = orig.type === "image" ? "Overlay" : "Campaign text";
          return (
            <div key={orig.id} className="flex items-center justify-between gap-2 rounded-lg border border-line px-2 py-1.5 text-sm">
              <span className={cn("truncate", !now && "text-muted-foreground line-through")}>
                {name}
                {orig.type === "text" && `: ${orig.text}`}
              </span>
              {now ? (
                <Button variant="ghost" size="sm" onClick={() => apply({ ...recipe, tracks: recipe.tracks.filter((tr) => tr.id !== orig.id) })}>
                  <Trash2 aria-hidden /> Remove
                </Button>
              ) : (
                <Button variant="ghost" size="sm" onClick={() => apply({ ...recipe, tracks: [...recipe.tracks, orig] })}>
                  <RotateCcw aria-hidden /> Put back
                </Button>
              )}
            </div>
          );
        })}
        {!originals.length && <p className="text-xs text-muted-foreground">The campaign has no text or overlay on the clip.</p>}
        <p className="text-xs text-muted-foreground">The campaign text and overlay stay in their place. Removing one turns the rule red if the campaign requires it.</p>
      </section>
    </div>
  );
});

/** Rubrikens text. I split står den i rutan på skarven, med en räknare mot gränserna där. */
function HeadlineField({ text, split, onChange }: { text: string; split: boolean; onChange: (text: string) => void }) {
  return (
    <>
      <TextField label={split ? "Text in the white box between the videos" : "Text at the top of the frame"} value={text} maxLength={HEADLINE_MAX} onChange={onChange} />
      {split && text && <HeadlineCount text={text} />}
    </>
  );
}

/** split: ord och tecken mot gränserna, och vad som är fel. */
function HeadlineCount({ text }: { text: string }) {
  const { words, chars, problem } = headlineCount(text);
  return (
    <p role="status" className={cn("text-xs tabular-nums", problem ? "text-[#fca5a5]" : "text-muted-foreground")}>
      {words} / {SEAM_HEADLINE.maxWords} words, {chars} / {SEAM_HEADLINE.maxChars} characters.{problem && ` ${problem}`}
    </p>
  );
}

const IN_NAMES: { value: TextAnimation["in"]; label: string }[] = [
  { value: "none", label: "None" },
  { value: "fade", label: "Fade" },
  { value: "pop", label: "Pop" },
  { value: "slide-up", label: "Slide up" },
  { value: "typewriter", label: "Typewriter" },
];
const OUT_NAMES: { value: TextAnimation["out"]; label: string }[] = [
  { value: "none", label: "None" },
  { value: "fade", label: "Fade" },
  { value: "pop", label: "Pop" },
  { value: "slide-down", label: "Slide down" },
];
const NO_ANIMATION: TextAnimation = { in: "none", out: "none", duration: 0.3 };

// Förhandsvisningen spelar när musen hålls över knappen. Bara CSS: in- och utanimationerna som i renderingen.
const PREVIEW_CSS = `
@keyframes ta-fade-in{from{opacity:0}to{opacity:1}}
@keyframes ta-fade-out{from{opacity:1}to{opacity:0}}
@keyframes ta-pop-in{0%{transform:scale(0)}70%{transform:scale(1.2)}100%{transform:scale(1)}}
@keyframes ta-pop-out{0%{transform:scale(1)}30%{transform:scale(1.2)}100%{transform:scale(0)}}
@keyframes ta-slide-up-in{from{transform:translateY(100%);opacity:0}to{transform:none;opacity:1}}
@keyframes ta-slide-down-out{from{transform:none;opacity:1}to{transform:translateY(100%);opacity:0}}
@keyframes ta-typewriter-in{from{clip-path:inset(0 100% 0 0)}to{clip-path:inset(0 0 0 0)}}
.ta-sample{display:inline-block}
@media (prefers-reduced-motion:no-preference){
[data-anim]:hover .ta-sample,[data-anim]:focus-visible .ta-sample{animation:var(--ta) 0.6s ease-out infinite alternate}
}`;

function Choices<T extends string>({ label, dir, value, options, onChange }: {
  label: string;
  dir: "in" | "out";
  value: T;
  options: { value: T; label: string }[];
  onChange: (v: T) => void;
}) {
  return (
    <div role="radiogroup" aria-label={label} className="space-y-1">
      <span className="block text-xs text-muted-foreground">{label}</span>
      <div className="flex flex-wrap gap-1">
        {options.map((o) => (
          <button
            key={o.value}
            type="button"
            role="radio"
            aria-checked={value === o.value}
            data-anim
            style={{ "--ta": o.value === "none" ? "none" : `ta-${o.value}-${dir}` } as React.CSSProperties}
            onClick={() => onChange(o.value)}
            className={cn(
              "rounded-md border border-line px-2 py-1 text-xs outline-none hover:border-brand focus-visible:ring-2 focus-visible:ring-brand",
              value === o.value && "border-brand bg-brand/15"
            )}
          >
            <span className="ta-sample">{o.label}</span>
          </button>
        ))}
      </div>
    </div>
  );
}

/** In- och utanimation för ett textlager. Håll musen över ett namn för att se animationen. */
function AnimationFields({ value, onChange }: { value?: TextAnimation; onChange: (v: TextAnimation, merge?: string) => void }) {
  const anim = value ?? NO_ANIMATION;
  return (
    <div className="space-y-2">
      <style>{PREVIEW_CSS}</style>
      <Choices label="Animation in" dir="in" value={anim.in} options={IN_NAMES} onChange={(v) => onChange({ ...anim, in: v })} />
      <Choices label="Animation out" dir="out" value={anim.out} options={OUT_NAMES} onChange={(v) => onChange({ ...anim, out: v })} />
      <NumberField label="Animation length (s)" value={anim.duration} min={0.1} max={2} onChange={(v) => onChange({ ...anim, duration: v }, "anim-duration")} />
    </div>
  );
}
