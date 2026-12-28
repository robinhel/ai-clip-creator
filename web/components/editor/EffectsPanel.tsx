"use client";

import { useMemo, useState } from "react";
import { Loader2, Trash2, Zap } from "lucide-react";
import { Button } from "@/components/ui/button";
import { clipEffects } from "@/lib/api";
import type { Recipe } from "@/lib/recipe";
import { fmtTime } from "./editorMath";
import { content, effectMoments, effectsMoved, effectStep, hasEffects, hasOwnZoom } from "./effects";
import type { Apply } from "./types";

interface Said {
  text: string;
  error: boolean;
  /** Receptet som texten gäller. */
  at: string;
}

interface Options {
  recipe: Recipe;
  apply: Apply;
  clipId: number;
  /** Sparar det som väntar, så att ingen autosparning pågår under anropet. */
  flush: () => Promise<unknown>;
  /** Receptet just nu, också efter ett await. */
  current: () => Recipe;
}

const reason = (err: unknown) => (err instanceof Error ? err.message : "Could not change the effects");

/** Lägger in eller tar bort effekterna, som ett steg i historiken. Körs en gång, i Workspace: raden och panelen delar
 * spärren, så att två anrop aldrig går samtidigt. */
export function useEffects({ recipe, apply, clipId, flush, current }: Options) {
  const [busy, setBusy] = useState<"add" | "remove" | null>(null);
  const [said, setSaid] = useState<Said | null>(null);
  const say = (text: string, error: boolean, at: Recipe) => setSaid({ text, error, at: content(at) });

  async function run(remove: boolean) {
    setBusy(remove ? "remove" : "add");
    setSaid(null);
    try {
      await flush();
      const sent = current();
      const res = await clipEffects(clipId, sent, remove);
      const step = effectStep(sent, current(), res.recipe);
      if (step === "changed") {
        say("You changed the clip while this was running, so nothing was added or removed. Press the button again.", true, current());
        return;
      }
      if (step === "same") return say(res.note ?? "Nothing changed in the clip.", false, sent);
      apply(step);
      if (res.note) say(res.note, false, step);
    } catch (err) {
      say(reason(err), true, current());
    } finally {
      setBusy(null);
    }
  }
  // Texten försvinner vid Undo och vid nästa ändring.
  return { busy, run, said: said?.at === content(recipe) ? said : null };
}

type Props = ReturnType<typeof useEffects> & { recipe: Recipe };

function Message({ said }: { said: Said | null }) {
  return (
    <>
      {said?.error && (
        <p role="alert" className="text-sm text-[#fca5a5]">
          {said.text}
        </p>
      )}
      <p role="status" className="text-sm text-warn empty:hidden">
        {said && !said.error && said.text}
      </p>
    </>
  );
}

/** Raden överst i editorn, i alla flikar, när Robins klippningar har flyttat effekterna. */
export function EffectsNotice({ recipe, busy, run, said }: Props) {
  const moved = useMemo(() => effectsMoved(recipe), [recipe]);
  if (!moved && !said) return null;
  return (
    <div className="flex flex-wrap items-center gap-3 border-b border-line px-3 py-2 text-sm">
      {moved && (
        <>
          <p role="status" className="text-warn">
            Your cuts moved the effects out of place.
          </p>
          <Button size="sm" onClick={() => void run(false)} disabled={!!busy}>
            {busy === "add" ? <Loader2 className="animate-spin" aria-hidden /> : <Zap aria-hidden />}
            Update effects
          </Button>
        </>
      )}
      <Message said={said} />
    </div>
  );
}

/** Riser, smäll och zoom vid klippets starkaste ögonblick. */
export function EffectsPanel({ recipe, busy, run, said, seekRel }: Props & { seekRel: (t: number) => void }) {
  const moments = effectMoments(recipe);
  const added = hasEffects(recipe);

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
      <Message said={said} />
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
      {hasOwnZoom(recipe) && (
        <p className="text-xs text-muted-foreground">The zoom is your own. Remove the effects only takes away the sounds. Change the zoom under Layout.</p>
      )}
      {added && (
        <Button variant="outline" size="sm" onClick={() => void run(true)} disabled={!!busy}>
          {busy === "remove" ? <Loader2 className="animate-spin" aria-hidden /> : <Trash2 aria-hidden />}
          Remove the effects
        </Button>
      )}
    </div>
  );
}
