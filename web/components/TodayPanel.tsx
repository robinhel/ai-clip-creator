"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { pollWhileVisible } from "@/lib/poll";
import { dateText, expectedPairs, goalText, groupPlan, nextStep, readyText, timeLeft, timeText } from "@/lib/today";
import { todayApi, type PlanSlot, type ScheduleResult, type TodayResponse } from "@/lib/todayApi";

const PLATFORM: Record<string, string> = { youtube: "YouTube", tiktok: "TikTok", instagram: "Instagram" };
const count = new Intl.NumberFormat("en-US");
const PACKS_HREF = "/setup?del=paket";

const SLOT_TEXT: Record<PlanSlot["state"], string> = {
  proposed: "Proposed",
  scheduled: "Scheduled",
  no_clip: "No approved clip left",
  full: "Daily limit reached",
};

function SlotRow({ slot }: { slot: PlanSlot }) {
  return (
    <li className="py-2.5" data-slot-state={slot.state}>
      <div className="flex flex-wrap items-baseline justify-between gap-x-4">
        <span className="font-medium">{slot.pack_name}</span>
        <span className="text-xs text-muted-foreground">{slot.reason ?? SLOT_TEXT[slot.state]}</span>
      </div>
      {slot.title && (
        <p className="text-muted-foreground">
          {slot.title}
          {slot.score != null ? ` · score ${slot.score}` : ""}
        </p>
      )}
      {slot.posts.length > 0 && (
        <ul className="mt-1 flex flex-wrap gap-1.5 text-xs">
          {slot.posts.map((p) => (
            <li key={`${p.platform}-${p.account}`} className="rounded-md border border-line px-2 py-0.5">
              {p.reminder ? `Reminder: post on ${PLATFORM[p.platform] ?? p.platform} yourself` : (PLATFORM[p.platform] ?? p.platform)} · {p.label} ·{" "}
              {timeText(p.at)}
            </li>
          ))}
        </ul>
      )}
    </li>
  );
}

function ScheduleAnswer({ result }: { result: ScheduleResult }) {
  return (
    <div role="status" className="rounded-lg border border-line bg-panel p-3 text-sm">
      <p className="font-medium">
        Scheduled {result.scheduled.length} {result.scheduled.length === 1 ? "post" : "posts"}.
        {result.skipped.length > 0 ? ` Skipped ${result.skipped.length}.` : ""}
      </p>
      {result.scheduled.length > 0 && (
        <ul className="mt-1 text-muted-foreground">
          {result.scheduled.map((s) => (
            <li key={s.post_id}>
              Clip {s.clip_id} · {PLATFORM[s.platform] ?? s.platform} · {timeText(s.at)}
            </li>
          ))}
        </ul>
      )}
      {result.skipped.length > 0 && (
        <ul className="mt-1 text-muted-foreground">
          {result.skipped.map((s, i) => (
            <li key={i}>
              {s.clip_id != null ? `Clip ${s.clip_id}: ` : ""}
              {s.reason}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** "Idag" överst på startsidan: dagens mål, plan, kö, inskickning, uppvärmning och vinnare. */
export function TodayPanel({ profile }: { profile: string }) {
  const [data, setData] = useState<TodayResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<ScheduleResult | null>(null);
  // Eget fel för schemaläggningen, så att omläsningen efteråt inte tömmer det.
  const [scheduleError, setScheduleError] = useState<string | null>(null);
  const [now, setNow] = useState(() => Date.now());

  const load = useCallback(() => {
    todayApi
      .today(profile)
      .then((t) => {
        setData(t);
        setNow(Date.now());
        setError(null);
      })
      .catch((err) => setError(err instanceof Error ? err.message : "Could not load today"));
  }, [profile]);

  // Läs om var 60:e sekund medan sidan syns, så att planen och tiden kvar håller sig aktuella.
  useEffect(() => {
    load();
    return pollWhileVisible(load, 60_000);
  }, [load]);

  // Klockan går var 30:e sekund, så att tiden kvar till Whop stämmer mellan omläsningarna.
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(id);
  }, []);

  async function schedule(slots: PlanSlot[]) {
    setBusy(true);
    setScheduleError(null);
    setResult(null);
    try {
      setResult(await todayApi.schedule(profile, { expected: expectedPairs(slots) }));
      load();
    } catch (err) {
      // Till exempel 409 när planen har ändrats: serverns text visas och den nya planen läses in.
      setScheduleError(err instanceof Error ? err.message : "Could not schedule the plan");
      load();
    } finally {
      setBusy(false);
    }
  }

  if (!data) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>Today</CardTitle>
        </CardHeader>
        <CardContent className="text-sm text-muted-foreground">
          {error ? (
            <p role="alert" className="text-destructive">
              {error}
            </p>
          ) : (
            <p>Loading today…</p>
          )}
        </CardContent>
      </Card>
    );
  }

  const groups = groupPlan(data.plan);
  const step = nextStep(data, now);

  return (
    <Card>
      <CardHeader>
        <CardTitle>Today</CardTitle>
        <CardDescription>
          {dateText(data.date)} · {goalText(data.goal)}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-5 text-sm">
        <div className="rounded-lg border border-brand/40 bg-brand/5 p-3" data-next-step>
          <p className="text-xs text-muted-foreground">Next step</p>
          {step.href ? (
            <Link href={step.href} className="font-medium underline-offset-4 hover:underline">
              {step.text}
            </Link>
          ) : (
            <p className="font-medium">{step.text}</p>
          )}
        </div>

        {(scheduleError ?? error) && (
          <p role="alert" className="text-destructive">
            {scheduleError ?? error}
          </p>
        )}
        {result && <ScheduleAnswer result={result} />}

        <section aria-label="Today's plan">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h3 className="font-semibold">Today&apos;s plan</h3>
            {groups.proposed.length > 0 && (
              <Button onClick={() => schedule(data.plan)} disabled={busy}>
                {busy ? "Scheduling…" : "Schedule today's plan"}
              </Button>
            )}
          </div>
          {data.plan.length === 0 ? (
            <p className="mt-2 text-muted-foreground">
              No channel packs yet.{" "}
              <Link href={PACKS_HREF} className="text-foreground underline underline-offset-4">
                Add one in Channel packs
              </Link>
              .
            </p>
          ) : (
            <ul className="divide-y divide-line">
              {/* Ett paket kan ha flera platser per dag, så nyckeln är platsens ordning. */}
              {[...groups.proposed, ...groups.scheduled, ...groups.waiting].map((s, i) => (
                <SlotRow key={`${s.pack_id}-${i}`} slot={s} />
              ))}
            </ul>
          )}
        </section>

        <div className="grid gap-4 sm:grid-cols-2">
          <section aria-label="To review">
            <h3 className="font-semibold">To review</h3>
            <Link href="/queue?tab=granska" className="text-muted-foreground underline-offset-4 hover:underline">
              {data.to_review === 1 ? "1 clip waits" : `${count.format(data.to_review)} clips wait`} for a yes or no.
            </Link>
          </section>

          <section aria-label="Submit on Whop">
            <h3 className="font-semibold">Submit on Whop</h3>
            {data.to_submit.length === 0 ? (
              <p className="text-muted-foreground">Nothing to submit.</p>
            ) : (
              <ul className="text-muted-foreground">
                {data.to_submit.map((s) => (
                  <li key={s.post_id}>
                    <Link href="/queue?tab=skicka-in" className="underline-offset-4 hover:underline">
                      {PLATFORM[s.platform] ?? s.platform} post · {timeLeft(s.deadline, now)}
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section aria-label="Warming up">
            <h3 className="font-semibold">Warming up</h3>
            {data.warming.length === 0 ? (
              <p className="text-muted-foreground">No accounts are warming up.</p>
            ) : (
              <ul className="text-muted-foreground">
                {data.warming.map((w) => (
                  <li key={`${w.platform}-${w.account}-${w.pack_name}`}>
                    {PLATFORM[w.platform] ?? w.platform} {w.label} ({w.pack_name}): {readyText(w.ready_on, data.date)}
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section aria-label="Winners">
            <h3 className="font-semibold">Winners, last 7 days</h3>
            {data.winners.length === 0 ? (
              <p className="text-muted-foreground">No views yet.</p>
            ) : (
              <ul className="text-muted-foreground">
                {data.winners.map((w) => (
                  <li key={`${w.clip_id}-${w.url}`}>
                    <a href={w.url} target="_blank" rel="noreferrer" className="underline-offset-4 hover:underline">
                      {w.title}
                    </a>{" "}
                    · {count.format(w.views)} views
                  </li>
                ))}
              </ul>
            )}
          </section>
        </div>
      </CardContent>
    </Card>
  );
}
