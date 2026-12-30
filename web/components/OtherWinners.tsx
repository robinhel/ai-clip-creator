"use client";

import { useEffect, useState } from "react";
import { ExternalLink, Search } from "lucide-react";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { hasCampaign } from "@/lib/campaignName";
import { generalApi } from "@/lib/generalApi";
import type { OtherWinner } from "@/lib/types";
import { useFindLike } from "@/components/learning/hooks";
import { FindStatus, Section } from "@/components/learning/shared";

const views = new Intl.NumberFormat("en-US", { notation: "compact" });
const SHOWN = 10;

/** Flest visningar först. Okända visningar sist. */
const byViews = (list: OtherWinner[]) => [...list].sort((a, b) => (b.views ?? -1) - (a.views ?? -1));

/** Andra kampanjers toppklipp i Learning. Find like this söker efter samma sorts ögonblick i kampanjens VOD
 * och öppnar chatten med sökningen. I General: de allmänna toppklippen, flest visningar först, och chatten i General. */
export function OtherWinners({ profileId }: { profileId: string }) {
  const general = !hasCampaign(profileId);
  const [winners, setWinners] = useState<OtherWinner[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const { busy, error: findError, findLike } = useFindLike(profileId);
  const error = findError ?? loadError;

  useEffect(() => {
    (general ? generalApi.winners().then(byViews) : api.campaign.profile.winners(profileId))
      .then(setWinners)
      .catch((err) => setLoadError(err instanceof Error ? err.message : "Could not load other winners."));
  }, [profileId]);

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
      {busy && <FindStatus />}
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
