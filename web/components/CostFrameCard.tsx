"use client";

import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { api } from "@/lib/api";
import { type WaitingFrame, waitingFrames } from "@/lib/costFrames";
import { pollWhileVisible } from "@/lib/poll";
import type { CampaignSession } from "@/lib/types";
import { usd } from "@/lib/utils";

const dollars = (value: number) => `US${usd.format(value)}`;

function FrameRow({ session, busy, onApprove }: { session: WaitingFrame; busy: number | null; onApprove: (session: WaitingFrame) => void }) {
  const wanted = dollars(session.wanted);
  return (
    <li className="flex flex-wrap items-center justify-between gap-3 py-2.5">
      <div className="min-w-0 break-words">
        <p className="font-medium">{session.title}</p>
        <p className="text-muted-foreground">
          {session.name} asks for {wanted}.{session.budget_usd > 0 && ` Approved now: ${dollars(session.budget_usd)}.`}
        </p>
      </div>
      <Button onClick={() => onApprove(session)} disabled={busy !== null} aria-label={`Approve ${wanted} for ${session.title}`}>
        {busy === session.id ? "Approving…" : `Approve ${wanted}`}
      </Button>
    </li>
  );
}

/** Överst på startsidan och Create clips, bara när en kampanjsession har föreslagit en kostnadsram: Robin godkänner den här. */
export function CostFrameCard() {
  const [sessions, setSessions] = useState<CampaignSession[]>([]);
  const [busy, setBusy] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [approved, setApproved] = useState("");

  // Ett fel här visas inte: resten av sidan säger redan när servern inte svarar.
  const load = useCallback(() => api.campaign.sessions().then((r) => setSessions(r.sessions), () => {}), []);

  useEffect(() => {
    load();
    return pollWhileVisible(load, 60_000);
  }, [load]);

  async function approve({ id, title, wanted }: WaitingFrame) {
    setBusy(id);
    setError(null);
    setApproved("");
    try {
      const saved = await api.campaign.approveBudget(id, wanted);
      setSessions((list) => list.map((s) => (s.id === id ? saved : s)));
      setApproved(`Approved ${dollars(wanted)} for ${title}.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not approve the cost frame");
      await load(); // efter ett 409 visas det nya förslaget
    } finally {
      setBusy(null);
    }
  }

  const waiting = waitingFrames(sessions);
  const card = waiting.length > 0 || error !== null;
  return (
    <div className={card || approved ? "w-full max-w-[1180px] space-y-3 px-4 pt-6 sm:px-6 md:px-11 md:pt-9" : "sr-only"}>
      {/* Kvittensen står kvar när kortet försvinner. Alltid i sidan, så att skärmläsaren läser upp den. */}
      <p role="status" className={approved ? "rounded-lg border border-line bg-panel p-3 text-sm font-medium" : "sr-only"}>
        {approved}
      </p>
      {card && (
        <Card className="ring-brand/40">
          <CardHeader>
            <CardTitle>Approve a cost frame</CardTitle>
            <CardDescription>
              The frame is the most a campaign session may spend on paid API calls. They stop when it is used up.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            {error && (
              <p role="alert" className="text-destructive">
                {error}
              </p>
            )}
            <ul className="divide-y divide-line">
              {waiting.map((s) => (
                <FrameRow key={s.id} session={s} busy={busy} onApprove={approve} />
              ))}
            </ul>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
