"use client";

import { Scissors, Timer, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { captionTrack, clipDuration, cutWords, normalizeCuts, removeFillers, shortenPauses, type Recipe } from "@/lib/recipe";
import { cn } from "@/lib/utils";
import { isCut, restoreSpan } from "./editorMath";
import type { Apply, Selection } from "./types";

interface Props {
  recipe: Recipe;
  rel: number;
  selection: Selection;
  onSelect: (sel: Selection) => void;
  apply: Apply;
  seekRel: (rel: number) => void;
}

/** Orden i klippet. Klick markerar, shift-klick markerar ett stycke, Delete stryker. Klick på ett struket ord tar tillbaka det. */
export function TranscriptPanel({ recipe, rel, selection, onSelect, apply, seekRel }: Props) {
  const words = captionTrack(recipe)?.words ?? [];
  const cuts = normalizeCuts(recipe.cuts, clipDuration(recipe));
  const picked = selection?.kind === "words" ? selection.indices : [];

  function click(e: React.MouseEvent, i: number) {
    const w = words[i];
    if (isCut(w, cuts)) {
      apply({ ...recipe, cuts: restoreSpan(recipe.cuts, w) });
      return;
    }
    if (e.shiftKey && picked.length) {
      const from = picked[0];
      const [lo, hi] = from < i ? [from, i] : [i, from];
      onSelect({ kind: "words", indices: [from, ...Array.from({ length: hi - lo + 1 }, (_, k) => lo + k).filter((k) => k !== from)] });
    } else {
      onSelect({ kind: "words", indices: [i] });
      seekRel(w.start);
    }
  }

  if (!words.length) return <p className="text-sm text-muted-foreground">The clip has no words.</p>;

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-2">
        <Button variant="outline" size="sm" onClick={() => apply(removeFillers(recipe))}>
          <Scissors aria-hidden /> Remove filler words
        </Button>
        <Button variant="outline" size="sm" onClick={() => apply(shortenPauses(recipe))}>
          <Timer aria-hidden /> Shorten pauses
        </Button>
        <Button
          variant="outline"
          size="sm"
          disabled={!picked.length}
          onClick={() => {
            apply(cutWords(recipe, picked));
            onSelect(null);
          }}
        >
          <Trash2 aria-hidden /> Delete words
        </Button>
      </div>
      <p className="text-xs text-muted-foreground">Click a word to select it, Shift-click to select more, Delete to remove. Click a grey word to bring it back.</p>
      <div className="flex flex-wrap gap-x-1 gap-y-1.5 text-sm leading-6" data-caption-words>
        {words.map((w, i) => {
          const cut = isCut(w, cuts);
          const active = w.start <= rel && rel < w.end;
          return (
            <button
              key={`${w.start}-${i}`}
              type="button"
              onClick={(e) => click(e, i)}
              aria-pressed={picked.includes(i)}
              title={cut ? "Removed. Click to bring it back." : undefined}
              className={cn(
                "rounded px-0.5 outline-none focus-visible:ring-2 focus-visible:ring-brand",
                cut && "text-muted-foreground/50 line-through",
                active && !cut && "bg-[#ffd700] text-black",
                picked.includes(i) && "bg-brand/40 text-white"
              )}
              style={w.style?.color ? { color: w.style.color } : undefined}
            >
              {w.text}
            </button>
          );
        })}
      </div>
    </div>
  );
}
