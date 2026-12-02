"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { ExternalLink, Loader2, Search } from "lucide-react";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { NO_CAMPAIGN } from "@/lib/campaignName";
import { generalApi } from "@/lib/generalApi";
import type { OtherWinner } from "@/lib/types";
import { Section } from "@/components/learning/shared";

const views = new Intl.NumberFormat("en-US", { notation: "compact" });
const SHOWN = 10;

/** Flest visningar först. Okända visningar sist. */
const byViews = (list: OtherWinner[]) => [...list].sort((a, b) => (b.views ?? -1) - (a.views ?? -1));

/** Andra kampanjers toppklipp i Learning. Find like this söker efter samma sorts ögonblick i kampanjens VOD
 * och öppnar chatten med sökningen. I General: de allmänna toppklippen, flest visningar först, och chatten i General. */
export function OtherWinners({ profileId }: { profileId: string }) {
  const general = profileId === NO_CAMPAIGN;
  const router = useRouter();
  const [winners, setWinners] = useState<OtherWinner[] | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    (profileId === NO_CAMPAIGN ? generalApi.winners().then(byViews) : api.campaign.profile.winners(profileId))
      .then(setWinners)
      .catch((err) => setError(err instanceof Error ? err.message : "Could not load other winners."));
  }, [profileId]);

  async function findLike(url: string) {
    setBusy(url);
    setError(null);
    try {
      const chat = await api.campaign.chats.create(profileId, "", url);
      router.push(general ? `/create?chatt=${chat.id}` : `/campaigns/${profileId}?tab=skapa&chatt=${chat.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "The search could not start.");
      setBusy(null);
    }
  }

  return (
    <Section
      id="winners"
      title={general ? "Top clips" : "Other winners"}
      hint={
        general
          ? "The most viewed clips from the campaigns the scout has read. Biggest first. Find like this looks for the same kind of moment in your videos."
          : "Top clips from other streamers. Find like this looks for the same kind of moment in your streams."
      }
    >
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
    </Section>
  );
}

function WinnerList({ winners, busy, onFind }: { winners: OtherWinner[]; busy: boolean; onFind: (url: string) => void }) {
  return winners.length === 0 ? (
    <p className="text-sm text-muted-foreground">No top clips from other campaigns yet.</p>
  ) : (
    <ol className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
      {winners.slice(0, SHOWN).map((w) => (
        <li key={w.url} data-winner={w.url} className="flex flex-col gap-1 rounded-2xl border border-line bg-panel p-4 text-sm">
          <a href={w.url} target="_blank" rel="noreferrer" className="inline-flex max-w-full items-center gap-1 font-semibold hover:underline">
            <span className="truncate">{w.title || w.url}</span> <ExternalLink className="size-3 shrink-0" aria-hidden />
          </a>
          {w.campaign && <p className="truncate text-xs text-muted-foreground">{w.campaign}</p>}
          <p className="text-xl font-bold tabular-nums">{w.views != null ? views.format(w.views) : "–"}</p>
          <p className="text-xs text-muted-foreground">{w.views != null ? "views" : "Views unknown"}</p>
          <Button size="sm" variant="outline" className="mt-2 self-start" onClick={() => onFind(w.url)} disabled={busy}>
            <Search aria-hidden />
            Find like this
          </Button>
        </li>
      ))}
    </ol>
  );
}
