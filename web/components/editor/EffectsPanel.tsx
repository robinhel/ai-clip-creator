"use client";

import { useMemo, useState } from "react";
import { Loader2, Trash2, Zap } from "lucide-react";
import { Button } from "@/components/ui/button";
import { clipEffects } from "@/lib/api";
import type { EffectsLevel, Recipe } from "@/lib/recipe";
import { fmtTime } from "./editorMath";
import { content, effectCount, effectMoments, effectsMoved, effectStep, hasOwnZoom, levelOf } from "./effects";
import { SelectField } from "./fields";
import type { Apply } from "./types";

const LEVELS: { value: EffectsLevel; label: string }[] = [
  { value: "full", label: "Whole clip" },
  { value: "moments", label: "Only the strongest moments" },
];
const ABOUT: Record<EffectsLevel, string> = {
  full: "Something new happens every few seconds: zooms, words that pop up and small sounds. The strongest moments get a rising sound and a big hit.",
  moments: "At most two moments get a rising sound, a hit and a smooth zoom. The rest of the clip stays calm.",
};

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
  // Nivån Robin har valt men inte lagt in än. Annars gäller nivån i receptet.
  const [picked, setPicked] = useState<EffectsLevel | null>(null);
  const inClip = useMemo(() => levelOf(recipe), [recipe]);
  const level = picked ?? inClip ?? "full";
  const say = (text: string, error: boolean, at: Recipe) => setSaid({ text, error, at: content(at) });

  /** next: nivån som läggs in. Raden uppdaterar med nivån som redan ligger i klippet. */
  async function run(remove: boolean, next: EffectsLevel = level) {
    setBusy(remove ? "remove" : "add");
    setSaid(null);
    try {
      await flush();
      const sent = current();
      const res = await clipEffects(clipId, sent, next, remove);
      const step = effectStep(sent, current(), res.recipe);
      if (step === "changed") {
        say("You changed the clip while this was running, so nothing was added or removed. Press the button again.", true, current());
        return;
      }
      if (step === "same") return say(res.note ?? "Nothing changed in the clip.", false, sent);
      apply(step);
      setPicked(null);
      if (res.note) say(res.note, false, step);
    } catch (err) {
      say(reason(err), true, current());
    } finally {
      setBusy(null);
    }
  }
  // Texten försvinner vid Undo och vid nästa ändring.
  const now = useMemo(() => (said ? content(recipe) : null), [said, recipe]);
  return { busy, run, said: said?.at === now ? said : null, inClip, level, setLevel: setPicked };
}

const counted = (n: number) => (n === 1 ? "1 effect" : `${n} effects`);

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
export function EffectsNotice({ recipe, busy, run, said, inClip }: Props) {
  const moved = useMemo(() => effectsMoved(recipe), [recipe]);
  if (!moved && !said) return null;
  return (
    <div className="flex flex-wrap items-center gap-3 border-b border-line px-3 py-2 text-sm">
      {moved && (
        <>
          <p role="status" className="text-warn">
            Your changes moved the effects out of place.
          </p>
          <Button size="sm" onClick={() => void run(false, inClip ?? undefined)} disabled={!!busy}>
            {busy === "add" ? <Loader2 className="animate-spin" aria-hidden /> : <Zap aria-hidden />}
            Update effects
          </Button>
        </>
      )}
      <Message said={said} />
    </div>
  );
}

/** Effekterna: nivån, de starkaste ögonblicken och hur många de är. */
export function EffectsPanel({ recipe, busy, run, said, inClip, level, setLevel, seekRel }: Props & { seekRel: (t: number) => void }) {
  const added = inClip !== null;
  const moments = useMemo(() => effectMoments(recipe), [recipe]);
  const count = useMemo(() => effectCount(recipe), [recipe]);
  const ownZoom = useMemo(() => hasOwnZoom(recipe), [recipe]);

  return (
    <div className="space-y-4">
      <section className="space-y-2">
        <SelectField label="Where" value={level} options={LEVELS} onChange={setLevel} />
        <Button size="sm" onClick={() => void run(false)} disabled={!!busy}>
          {busy === "add" ? <Loader2 className="animate-spin" aria-hidden /> : <Zap aria-hidden />}
          {added ? "Update effects" : "Add effects"}
        </Button>
        <p className="text-xs text-muted-foreground">
          {ABOUT[level]}
        </p>
      </section>
      <Message said={said} />
      {added && (
        <p className="text-sm">
          {counted(count)} in the clip
        </p>
      )}
      {moments.length > 0 && (
        <section className="space-y-2">
          <h3 className="text-sm font-medium">Strongest moments</h3>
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
      <p className="text-xs text-muted-foreground">Move sounds and words in the timeline. Change sounds under Music, words under Text and zooms under Layout.</p>
      {ownZoom && (
        <p className="text-xs text-muted-foreground">You have a zoom of your own. Remove the effects leaves it in the clip.</p>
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
