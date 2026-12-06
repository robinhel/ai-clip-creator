"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api } from "@/lib/api";
import { creatorName, experienceText, parseCreatorPoints } from "@/lib/scoutTrust";
import type { OrganizerExperience, ScoutCampaign, ScoutCreatorQuestion } from "@/lib/types";

const errorText = (err: unknown, fallback: string) => (err instanceof Error ? err.message : fallback);

/** Claudes fyra frågor om kreatören, under delen Creator. */
export function CreatorQuestions({ questions }: { questions: ScoutCreatorQuestion[] }) {
  if (!questions.length) return null;
  return (
    <ul data-creator-questions className="mt-1.5 space-y-1 text-[13px] sm:col-span-2">
      {questions.map((q) => (
        <li key={q.key} className="grid gap-x-4 sm:grid-cols-[250px_minmax(0,1fr)]">
          <span className="flex justify-between gap-2 pl-3 text-muted-foreground">
            {q.label}
            <span className="tabular-nums">
              {q.points} of {q.max}
            </span>
          </span>
          <span className="text-muted-foreground">{q.why}</span>
        </li>
      ))}
    </ul>
  );
}

/** Robin rättar kreatörens poäng (0–20). Rättelsen vinner över Claudes tills han tar bort den. */
export function CreatorOverride({ login, override, onChanged }: {
  login: string;
  override: number | null;
  onChanged?: () => void;
}) {
  const [saved, setSaved] = useState(override);
  const [text, setText] = useState(override != null ? String(override) : "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const points = parseCreatorPoints(text);

  async function save(next: number | null) {
    setBusy(true);
    setError(null);
    try {
      await api.campaign.scout.setCreator(login, next);
      setSaved(next);
      if (next == null) setText("");
      onChanged?.();
    } catch (err) {
      setError(errorText(err, "Could not save the points"));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div data-creator-override className="mt-2 flex flex-wrap items-center gap-2 text-[13px] sm:col-span-2">
      <label htmlFor={`creator-${login}`} className="text-muted-foreground">
        Your points for {creatorName(login)} (0–20)
      </label>
      <Input
        id={`creator-${login}`}
        type="number"
        min={0}
        max={20}
        step={1}
        inputMode="numeric"
        className="h-8 w-20"
        value={text}
        aria-invalid={text !== "" && points === undefined}
        onChange={(e) => setText(e.target.value)}
      />
      <Button variant="outline" className="h-8" disabled={busy || points === undefined || points === saved} onClick={() => save(points ?? null)}>
        Save
      </Button>
      {saved != null && (
        <Button variant="ghost" className="h-8" disabled={busy} onClick={() => save(null)}>
          Remove your points
        </Button>
      )}
      {error && (
        <p role="alert" className="w-full text-bad">
          {error}
        </p>
      )}
    </div>
  );
}

const NONE: OrganizerExperience = { paid: 0, rejected: 0, unpaid: 0, banned: false };

/** Robins erfarenhet av arrangören, under delen Reliability. Avstängd och nekade skriver han här. */
export function OrganizerControls({ campaign: c, onChanged }: { campaign: ScoutCampaign; onChanged?: () => void }) {
  const [exp, setExp] = useState(c.organizer_experience ?? NONE);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const brand = c.organizer ?? "";
  if (!brand) return null; // äldre server utan arrangören

  async function save(body: { banned?: boolean; rejected?: number }) {
    setBusy(true);
    setError(null);
    try {
      setExp(await api.campaign.scout.setOrganizer(brand, body));
      onChanged?.();
    } catch (err) {
      setError(errorText(err, "Could not save"));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div data-organizer className="mt-2 flex flex-wrap items-center gap-2 text-[13px] sm:col-span-2">
      <span className="text-muted-foreground">
        Your experience with {brand}: {experienceText(exp)}
        {exp.banned && ", banned"}.
      </span>
      <Button variant={exp.banned ? "destructive" : "outline"} className="h-8" aria-pressed={exp.banned} disabled={busy} onClick={() => save({ banned: !exp.banned })}>
        I was banned
      </Button>
      <Button variant="outline" className="h-8" disabled={busy} onClick={() => save({ rejected: exp.rejected + 1 })}>
        +1 rejected
      </Button>
      <Button variant="outline" className="h-8" disabled={busy || exp.rejected === 0} onClick={() => save({ rejected: exp.rejected - 1 })}>
        −1 rejected
      </Button>
      {error && (
        <p role="alert" className="w-full text-bad">
          {error}
        </p>
      )}
    </div>
  );
}
