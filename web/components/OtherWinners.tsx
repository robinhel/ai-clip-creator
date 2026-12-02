"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { ExternalLink, Loader2, Search } from "lucide-react";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import type { OtherWinner } from "@/lib/types";

const views = new Intl.NumberFormat("en-US", { notation: "compact" });
const SHOWN = 10;

/** Andra kampanjers toppklipp i Learning. Find like this söker efter samma sorts ögonblick i kampanjens VOD
 * och öppnar chatten med sökningen. */
export function OtherWinners({ profileId }: { profileId: string }) {
  const router = useRouter();
  const [winners, setWinners] = useState<OtherWinner[] | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api.campaign.profile
      .winners(profileId)
      .then(setWinners)
      .catch((err) => setError(err instanceof Error ? err.message : "Could not load other winners."));
  }, [profileId]);

  async function findLike(url: string) {
    setBusy(url);
    setError(null);
    try {
      const chat = await api.campaign.chats.create(profileId, "", url);
      router.push(`/campaigns/${profileId}?tab=skapa&chatt=${chat.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "The search could not start.");
      setBusy(null);
    }
  }

  return (
    <section>
      <h2 className="mb-1 text-[13px] text-muted-foreground">Other winners</h2>
      <p className="mb-3 text-xs text-muted-foreground">
        Top clips from other streamers. Find like this looks for the same kind of moment in your streams.
      </p>
      {error && (
        <p role="alert" className="mb-3 max-w-[640px] text-sm text-bad">
          {error}
        </p>
      )}
      {busy && (
        <p role="status" className="mb-3 flex items-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="size-4 animate-spin" aria-hidden /> Getting the model clip and searching… This can take
          a few minutes.
        </p>
      )}
      {winners && <WinnerList winners={winners} busy={busy !== null} onFind={findLike} />}
    </section>
  );
}

function WinnerList({ winners, busy, onFind }: { winners: OtherWinner[]; busy: boolean; onFind: (url: string) => void }) {
  return winners.length === 0 ? (
    <p className="text-sm text-muted-foreground">No top clips from other campaigns yet.</p>
  ) : (
    <ol className="divide-y divide-line rounded-[10px] border border-line bg-panel">
      {winners.slice(0, SHOWN).map((w) => (
        <li key={w.url} data-winner={w.url} className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 px-4 py-3 text-sm">
          <div className="min-w-0 space-y-0.5">
            <a href={w.url} target="_blank" rel="noreferrer" className="inline-flex max-w-full items-center gap-1 font-medium hover:underline">
              <span className="truncate">{w.title || w.url}</span> <ExternalLink className="size-3 shrink-0" aria-hidden />
            </a>
            <p className="text-xs text-muted-foreground">
              {w.views != null ? `${views.format(w.views)} views` : "Views unknown"}
              {w.campaign ? `, ${w.campaign}` : ""}
            </p>
          </div>
          <Button size="sm" variant="outline" onClick={() => onFind(w.url)} disabled={busy}>
            <Search aria-hidden />
            Find like this
          </Button>
        </li>
      ))}
    </ol>
  );
}
