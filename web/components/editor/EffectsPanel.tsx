"use client";

import { useState } from "react";
import { Loader2, Trash2, Zap } from "lucide-react";
import { Button } from "@/components/ui/button";
import { clipEffects } from "@/lib/api";
import type { Recipe } from "@/lib/recipe";
import { fmtTime } from "./editorMath";
import { effectMoments, effectStep, hasEffects } from "./effects";
import type { Apply } from "./types";

interface Props {
  recipe: Recipe;
  apply: Apply;
  clipId: number;
  seekRel: (t: number) => void;
  /** Sparar det som väntar, så att ingen autosparning pågår under anropet. */
  flush: () => Promise<unknown>;
  /** Receptet just nu, också efter ett await. */
  current: () => Recipe;
}

/** Riser, smäll och zoom vid klippets starkaste ögonblick. Allt läggs som ett steg i historiken. */
export function EffectsPanel({ recipe, apply, clipId, seekRel, flush, current }: Props) {
  const [busy, setBusy] = useState<"add" | "remove" | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const moments = effectMoments(recipe);
  const added = hasEffects(recipe);

  async function run(remove: boolean) {
    setBusy(remove ? "remove" : "add");
    setNote(null);
    setError(null);
    try {
      await flush();
      const sent = current();
      const res = await clipEffects(clipId, sent, remove);
      const step = effectStep(sent, current(), res.recipe);
      if (step === "changed") {
        setError("You changed the clip while this was running, so nothing was added or removed. Press the button again.");
        return;
      }
      if (step !== "same") apply(step);
      setNote(res.note ?? (step === "same" ? "Nothing changed in the clip." : null));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not change the effects");
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="space-y-4">
      <section className="space-y-2">
        <Button size="sm" onClick={() => void run(false)} disabled={!!busy}>
          {busy === "add" ? <Loader2 className="animate-spin" aria-hidden /> : <Zap aria-hidden />}
          {added ? "Find the moments again" : "Add riser, hit and zoom"}
        </Button>
        <p className="text-xs text-muted-foreground">
          A short rising sound builds tension. A hit releases it, and the picture zooms in smoothly. At most two per clip.
        </p>
      </section>
      {error && (
        <p role="alert" className="text-sm text-[#fca5a5]">
          {error}
        </p>
      )}
      <p role="status" className="text-sm text-warn empty:hidden">
        {note}
      </p>
      {moments.length > 0 && (
        <section className="space-y-2">
          <h3 className="text-sm font-medium">Moments</h3>
          {moments.map((m) => (
            <button
              key={m.id}
              type="button"
              onClick={() => seekRel(m.t)}
              className="flex w-full items-baseline gap-2 rounded-lg border border-line px-2 py-1.5 text-left text-sm outline-none hover:border-brand focus-visible:ring-2 focus-visible:ring-brand"
            >
              <span className="shrink-0 text-xs text-muted-foreground tabular-nums">{fmtTime(m.t)}</span>
              <span>{m.text || "No words here"}</span>
            </button>
          ))}
        </section>
      )}
      <p className="text-xs text-muted-foreground">You can move the sounds in the timeline and change them under Music.</p>
      {added && (
        <Button variant="outline" size="sm" onClick={() => void run(true)} disabled={!!busy}>
          {busy === "remove" ? <Loader2 className="animate-spin" aria-hidden /> : <Trash2 aria-hidden />}
          Remove the effects
        </Button>
      )}
    </div>
  );
}
