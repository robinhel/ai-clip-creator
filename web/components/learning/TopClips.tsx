import Link from "next/link";
import { ExternalLink } from "lucide-react";
import { PLATFORM_LABEL } from "@/components/CampaignStatusBadge";
import type { CampaignLearning, Platform } from "@/lib/types";
import { topClips } from "./numbers";
import { CARD, dateText, Empty, num, POSTED_HREF, Section } from "./shared";

const platformText = (p: Platform) => PLATFORM_LABEL[p] ?? p;

/** De tre postade klippen med flest visningar som kort, och alla inlägg hopfällda under dem. */
export function TopClips({ views }: { views: CampaignLearning["views"] }) {
  const top = topClips(views);
  const link = (
    <Link href={POSTED_HREF} className="text-sm underline underline-offset-4">
      Open posted clips
    </Link>
  );
  return (
    <Section id="top" title="Top clips" hint="Your posted clips with the most views." extra={link}>
      {top.length === 0 ? (
        <Empty>No views yet. The top clips show here when posted clips get views.</Empty>
      ) : (
        <ol className="grid gap-3 md:grid-cols-3">
          {top.map((c, i) => (
            <li key={c.clip_id} data-top-clip={c.clip_id} className={`${CARD} flex gap-3`}>
              <span className="grid size-7 shrink-0 place-items-center rounded-lg bg-brand/15 text-sm font-bold text-brand">{i + 1}</span>
              <div className="min-w-0">
                <p className="truncate text-sm font-semibold">{c.title}</p>
                <p className="text-xs text-muted-foreground">
                  {[c.platforms.map(platformText).join(", "), c.created && dateText(c.created)].filter(Boolean).join(" · ")}
                </p>
                <p className="mt-1 text-xl font-bold tabular-nums">{num.format(c.views)}</p>
                <p className="text-xs text-muted-foreground">
                  views · {num.format(c.likes)} likes ·{" "}
                  <a href={c.url} target="_blank" rel="noreferrer" className="underline underline-offset-2">
                    Open post
                  </a>
                </p>
              </div>
            </li>
          ))}
        </ol>
      )}
      {views.length > 0 && <AllPosts views={views} />}
    </Section>
  );
}

/** Kampanjens inlägg med visningar och likes, nyast först. Hopfällda. */
function AllPosts({ views }: { views: CampaignLearning["views"] }) {
  return (
    <details className="mt-3 rounded-[10px] border border-line bg-background px-3 py-2">
      <summary className="cursor-pointer text-[13px] text-muted-foreground">All posts ({views.length})</summary>
      <ol className="mt-2 divide-y divide-line">
        {views.map((v) => (
          <li key={`${v.clip_id}-${v.platform}-${v.url}`} className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1 py-2 text-sm">
            <div className="min-w-0 space-y-0.5">
              <a href={v.url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 font-medium hover:underline">
                <span className="truncate">{v.title || v.url}</span> <ExternalLink className="size-3 shrink-0" aria-hidden />
              </a>
              <p className="text-xs text-muted-foreground">{[platformText(v.platform), v.created && dateText(v.created)].filter(Boolean).join(" · ")}</p>
            </div>
            <p className="shrink-0 text-xs text-muted-foreground tabular-nums">
              {v.views != null ? `${num.format(v.views)} views` : "views not in yet"}
              {v.likes != null && ` · ${num.format(v.likes)} likes`}
            </p>
          </li>
        ))}
      </ol>
    </details>
  );
}
