"use client";

import { useState } from "react";
import { Loader2, Undo2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";
import { type Suggestion, suggestionsApi } from "@/lib/suggestionsApi";
import type { ProfileChange, ProfileChanges } from "@/lib/types";
import { changesProgressText } from "@/lib/winners";
import { suggestionText, undoError } from "./checkText";
import { valueText } from "./numbers";
import { Alert, CARD, message, ProgressBar, whenText } from "./shared";

type Note = { text: string; bad: boolean };

/** När ändringen gjordes, och om den är ångrad eller ändrad av dig. */
function changeState(c: ProfileChange): string {
  const made = `Changed ${whenText(c.at)}`;
  if (c.status === "undone") return `${made} · undone${c.undone_at ? ` ${whenText(c.undone_at)}` : ""}`;
  if (c.status === "changed_by_you") return `${made} · you have changed it yourself`;
  if (c.status === "replaced") return `${made} · replaced by a newer change`;
  return made;
}

/** Förslagen för det du har satt själv, och inställningar som appen själv ändrade, med Ångra. Utan ändringar: en stapel
 * för hur många klipp som är mätta av de som behövs. reload läser förslagen och listan igen. */
export function WhatChanged({ id, suggestions = [], changes, error, reload }: {
  id: string;
  suggestions?: Suggestion[];
  changes: ProfileChanges | null;
  error: string | null;
  reload: () => void;
}) {
  const [undoing, setUndoing] = useState<number | null>(null);
  const [notes, setNotes] = useState<Record<number, Note>>({});
  /** Svaret på Use this. Försvinner när en ändring ångras. */
  const [used, setUsed] = useState<Note | null>(null);

  async function undo(c: ProfileChange) {
    setUndoing(c.id);
    try {
      const res = await api.campaign.profile.undoChange(id, c.id);
      setNotes({ [c.id]: { text: res.message, bad: false } }); // råd på andra rader gäller inte längre
      setUsed(null);
      reload();
    } catch (err) {
      setNotes((n) => ({ ...n, [c.id]: { text: undoError(c.key, changes?.changes ?? [], err), bad: true } }));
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
      <Suggestions id={id} suggestions={suggestions} note={used} setNote={setUsed} reload={reload} />
      {error && <Alert>The app&apos;s changes could not be loaded. {error}</Alert>}
      {changes && (
        <>
          <p className="mb-2 text-xs text-muted-foreground">
            The app looks for a pattern in {changes.progress.needed} or more measured clips. The pattern must not look like
            luck. Then the app changes the setting, but only if you have not set it yourself. It can also add hashtags to
            yours. You can undo each change.
          </p>
          {changes.changes.length === 0 ? (
            suggestions.length === 0 && <Collecting {...changes.progress} />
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

/** Förslagen, med knappen som använder dem. Svaret står kvar när förslaget är borta. */
function Suggestions({ id, suggestions, note, setNote, reload }: {
  id: string;
  suggestions: Suggestion[];
  note: Note | null;
  setNote: (note: Note | null) => void;
  reload: () => void;
}) {
  const [using, setUsing] = useState<string | null>(null);

  async function use(suggestion: Suggestion) {
    setUsing(suggestion.field);
    setNote(null);
    try {
      setNote({ text: (await suggestionsApi.use(id, suggestion)).message, bad: false });
      reload();
    } catch (err) {
      setNote({ text: message(err), bad: true });
    } finally {
      setUsing(null);
    }
  }

  if (suggestions.length === 0 && !note) return null;
  return (
    <div className="mb-4 border-b border-line pb-3 text-sm">
      {suggestions.length > 0 && (
        <>
          <h3 className="font-medium">Suggestions</h3>
          <p className="text-xs text-muted-foreground">You set this yourself, so the app only suggests.</p>
          <ul className="divide-y divide-line">
            {suggestions.map((s) => (
              <SuggestionRow key={s.field} suggestion={s} using={using} onUse={() => use(s)} />
            ))}
          </ul>
        </>
      )}
      {note && (
        <p role={note.bad ? "alert" : "status"} className={note.bad ? "text-xs text-bad" : "text-xs"}>
          {note.text}
        </p>
      )}
    </div>
  );
}

function SuggestionRow({ suggestion: s, using, onUse }: { suggestion: Suggestion; using: string | null; onUse: () => void }) {
  const { label, from, to } = suggestionText(s);
  return (
    <li data-suggestion={s.field} className="flex items-start justify-between gap-3 py-3">
      <div className="min-w-0 space-y-1">
        <p>
          <span className="font-medium">{label}:</span> {from} &rarr; <span className="font-semibold">{to}</span>
        </p>
        <p className="text-xs">Why: {s.why}</p>
        <p className="text-xs text-muted-foreground">Based on {s.clips} clips</p>
      </div>
      <Button size="sm" onClick={onUse} disabled={using !== null} aria-label={`Use this: ${label} ${to}`}>
        {using === s.field && <Loader2 className="animate-spin" aria-hidden />}
        Use this
      </Button>
    </li>
  );
}

/** Inga ändringar ännu: hur många klipp som är mätta, som text och stapel. */
function Collecting({ measured, needed }: { measured: number; needed: number }) {
  return (
    <div className="text-sm">
      <p>{changesProgressText(measured, needed)}</p>
      <ProgressBar value={measured} needed={needed} />
    </div>
  );
}

/** En ändring: nyckel, gammalt och nytt värde, varför, tid och Ångra medan den gäller. note är svaret på Ångra. */
function ChangeRow({ change: c, note, undoing, onUndo }: {
  change: ProfileChange;
  note?: Note;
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
