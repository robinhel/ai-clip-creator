"use client";

import { useEffect, useState } from "react";
import { Loader2, Undo2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { ProfileChange, ProfileChanges } from "@/lib/types";
import { Alert, CARD, message, whenText } from "./shared";

/** Ett värde i profilen som text. Listor (hashtags) med kommatecken, inget värde som ett streck. */
function valueText(value: unknown): string {
  if (Array.isArray(value)) return value.length ? value.join(", ") : "–";
  if (value == null || value === "") return "–";
  return typeof value === "object" ? JSON.stringify(value) : String(value);
}

/** När ändringen gjordes, och om den är ångrad eller ändrad av dig. */
function changeState(c: ProfileChange): string {
  const made = `Changed ${whenText(c.at)}`;
  if (c.status === "undone") return `${made} · undone${c.undone_at ? ` ${whenText(c.undone_at)}` : ""}`;
  if (c.status === "changed_by_you") return `${made} · you have changed it yourself`;
  if (c.status === "replaced") return `${made} · replaced by a newer change`;
  return made;
}

/** Inställningar som appen själv ändrade, med Ångra. Utan ändringar: en stapel för hur många klipp som är mätta
 * av de som behövs. reload läser listan igen efter Ångra. */
export function WhatChanged({ id, changes, error, reload }: {
  id: string;
  changes: ProfileChanges | null;
  error: string | null;
  reload: () => void;
}) {
  const [undoing, setUndoing] = useState<number | null>(null);
  const [notes, setNotes] = useState<Record<number, { text: string; bad: boolean }>>({});

  useEffect(() => setNotes({}), [id]);

  async function undo(c: ProfileChange) {
    setUndoing(c.id);
    try {
      const res = await api.campaign.profile.undoChange(id, c.id);
      setNotes((n) => ({ ...n, [c.id]: { text: res.message, bad: false } }));
      reload();
    } catch (err) {
      setNotes((n) => ({ ...n, [c.id]: { text: message(err), bad: true } }));
    } finally {
      setUndoing(null);
    }
  }

  return (
    <section id="changed" className={`${CARD} scroll-mt-6`}>
      <div className="mb-1 flex items-baseline justify-between gap-3">
        <h2 className="text-lg font-semibold">What the app changed</h2>
        {changes && (
          <span className="rounded-full border border-brand/40 bg-brand/10 px-2.5 py-0.5 text-xs tabular-nums">
            {changes.progress.measured} of {changes.progress.needed} clips measured
          </span>
        )}
      </div>
      {error && <Alert>The app&apos;s changes could not be loaded. {error}</Alert>}
      {changes && (
        <>
          <p className="mb-2 text-xs text-muted-foreground">
            The app changes a setting when {changes.progress.needed} measured clips show the same pattern. You can undo
            each change.
          </p>
          {changes.changes.length === 0 ? (
            <Collecting {...changes.progress} />
          ) : (
            <ol className="divide-y divide-line">
              {changes.changes.map((c) => (
                <ChangeRow key={c.id} change={c} note={notes[c.id]} undoing={undoing} onUndo={() => undo(c)} />
              ))}
            </ol>
          )}
        </>
      )}
    </section>
  );
}

/** Inga ändringar ännu: hur många klipp som är mätta, som text och stapel. */
function Collecting({ measured, needed }: { measured: number; needed: number }) {
  const pct = needed > 0 ? Math.min(100, (measured / needed) * 100) : 0;
  return (
    <div className="text-sm">
      <p>
        Collecting, {measured} of {needed} clips.
      </p>
      <div className="mt-2 h-2 overflow-hidden rounded-full bg-line" aria-hidden>
        <div className="h-full rounded-full bg-brand" style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
}

/** En ändring: nyckel, gammalt och nytt värde, varför, tid och Ångra medan den gäller. note är svaret på Ångra. */
function ChangeRow({ change: c, note, undoing, onUndo }: {
  change: ProfileChange;
  note?: { text: string; bad: boolean };
  undoing: number | null;
  onUndo: () => void;
}) {
  return (
    <li className={cn("flex items-start justify-between gap-3 py-3 text-sm", c.status === "undone" && "opacity-60")}>
      <div className="min-w-0 space-y-1">
        <p>
          <span className="font-medium">{c.key}</span>{" "}
          <span className="text-muted-foreground line-through">{valueText(c.old_value)}</span> &rarr;{" "}
          <span className="font-semibold text-good">{valueText(c.new_value)}</span>
        </p>
        {c.why && <p className="text-xs">Why: {c.why}</p>}
        <p className="text-xs text-muted-foreground">{changeState(c)}</p>
        {note && (
          <p role={note.bad ? "alert" : "status"} className={note.bad ? "text-xs text-bad" : "text-xs"}>
            {note.text}
          </p>
        )}
      </div>
      {c.status === "active" && (
        <Button variant="outline" size="sm" onClick={onUndo} disabled={undoing !== null}>
          {undoing === c.id ? <Loader2 className="animate-spin" aria-hidden /> : <Undo2 aria-hidden />}
          Undo
        </Button>
      )}
    </li>
  );
}
