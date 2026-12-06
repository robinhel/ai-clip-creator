import type { ReactNode } from "react";
import { ExternalLink } from "lucide-react";
import { PLATFORM_LABEL } from "@/components/CampaignStatusBadge";
import type { FastWinner, Platform } from "@/lib/types";
import { ratioText } from "@/lib/winners";
import { CARD, Empty, Section } from "./shared";

/** Ett kort per snabb vinnare: titel, plattform och konto, kvoten, länken och antal varianter. children: en knapp. */
export function WinnerCard({ winner, children }: { winner: FastWinner; children?: ReactNode }) {
  const platform = PLATFORM_LABEL[winner.platform as Platform] ?? winner.platform;
  return (
    <li data-winner={winner.clip_id} className={`${CARD} flex flex-col gap-1`}>
      <p className="truncate text-sm font-semibold">{winner.title || `Clip ${winner.clip_id}`}</p>
      <p className="text-xs text-muted-foreground">{[platform, winner.account].filter(Boolean).join(" · ")}</p>
      <p className="text-sm font-medium text-good">{ratioText(winner.ratio)}</p>
      <p className="text-xs text-muted-foreground">
        {winner.variants} variant{winner.variants === 1 ? "" : "s"}
        {winner.url && (
          <>
            {" · "}
            <a href={winner.url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 underline underline-offset-2">
              Open post <ExternalLink className="size-3" aria-hidden />
            </a>
          </>
        )}
      </p>
      {children}
    </li>
  );
}

/** Kampanjens egna snabba vinnare i Learning. Utan knapp: varianter görs i Editing. */
export function OwnWinners({ winners }: { winners: FastWinner[] }) {
  return (
    <Section id="own-winners" title="Your fast winners" hint="Posts that got views at least twice as fast as the campaign median.">
      {winners.length === 0 ? (
        <Empty>No fast winners yet. Posts are measured 1 and 3 hours after posting.</Empty>
      ) : (
        <ul className="grid gap-3 md:grid-cols-3">
          {winners.map((w) => (
            <WinnerCard key={w.clip_id} winner={w} />
          ))}
        </ul>
      )}
    </Section>
  );
}
