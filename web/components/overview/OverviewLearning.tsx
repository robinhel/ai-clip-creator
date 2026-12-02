import Link from "next/link";
import { PLATFORM_LABEL } from "@/components/CampaignStatusBadge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { topClips, valueText, weekYes } from "@/components/learning/numbers";
import { POSTED_HREF } from "@/components/learning/shared";
import { latestChanges } from "@/lib/overviewData";
import { cn } from "@/lib/utils";
import type { CampaignLearning, ProfileChanges } from "@/lib/types";

const count = new Intl.NumberFormat("en-US");
const dayName = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric" });
const link = "text-sm text-brand underline-offset-4 hover:underline";

function CardHead({ title, hint, href, linkText }: { title: string; hint: string; href: string; linkText: string }) {
  return (
    <CardHeader>
      <div className="flex items-baseline justify-between gap-3">
        <CardTitle>{title}</CardTitle>
        <Link href={href} className={link}>
          {linkText}
        </Link>
      </div>
      <CardDescription>{hint}</CardDescription>
    </CardHeader>
  );
}

/** De tre postade klippen med flest visningar. null: /learning gick inte att läsa. */
export function TopClips({ learning }: { learning: CampaignLearning | null }) {
  const top = learning ? topClips(learning.views) : [];
  return (
    <Card aria-label="Top clips">
      <CardHead title="Top clips" hint="Your 3 posted clips with the most views." href={POSTED_HREF} linkText="Open posted clips" />
      <CardContent>
        {top.length === 0 ? (
          <p className="text-sm text-muted-foreground">{learning ? "No views yet." : "Could not load the views."}</p>
        ) : (
          <ol className="grid gap-3 sm:grid-cols-3">
            {top.map((clip, i) => (
              <li key={clip.clip_id} data-top-clip={clip.clip_id} className="flex gap-3 rounded-xl border border-line bg-background p-2.5">
                <span aria-hidden className="grid aspect-[9/16] w-11 shrink-0 place-items-center rounded-lg bg-brand/20 text-sm font-bold text-brand">
                  {i + 1}
                </span>
                <div className="min-w-0">
                  <p className="line-clamp-2 text-[13px] font-semibold leading-snug">{clip.title}</p>
                  <p className="mt-1.5 text-xl font-bold tabular-nums">{count.format(clip.views)}</p>
                  <p className="text-xs text-muted-foreground">
                    views · {clip.platforms.map((p) => PLATFORM_LABEL[p] ?? p).join(", ")} ·{" "}
                    <a href={clip.url} target="_blank" rel="noreferrer" className="underline underline-offset-4 hover:text-foreground">
                      Open post
                    </a>
                  </p>
                </div>
              </li>
            ))}
          </ol>
        )}
      </CardContent>
    </Card>
  );
}

/** Appens tre senaste ändringar i kampanjen, och andelen ja den här veckan. Ångra finns bara i Learning. */
export function AppLearned({ changes, learning }: { changes: ProfileChanges | null; learning: CampaignLearning | null }) {
  const latest = changes ? latestChanges(changes.changes) : [];
  const yes = learning ? weekYes(learning.yes_rate_weeks) : null;
  return (
    <Card aria-label="What the app changed">
      <CardHead title="What the app changed" hint="The latest changes the app made to this campaign." href="/learning" linkText="Open Learning" />
      <CardContent className="space-y-3">
        {!changes && <p className="text-sm text-muted-foreground">Could not load the changes.</p>}
        {changes && latest.length === 0 && (
          <p className="text-sm text-muted-foreground">
            No changes yet. Collecting, {changes.progress.measured} of {changes.progress.needed} clips measured.
          </p>
        )}
        {latest.length > 0 && (
          <ul className="divide-y divide-line text-sm">
            {latest.map((c) => (
              <li key={c.id} data-change={c.id} className={cn("py-2.5", c.status === "undone" && "opacity-55")}>
                <p>
                  <span className="font-semibold">{c.key}</span>{" "}
                  <span className="text-muted-foreground line-through">{valueText(c.old_value)}</span> →{" "}
                  <span className="text-good">{valueText(c.new_value)}</span>
                  {c.status === "undone" && <span className="ml-2 text-xs text-muted-foreground">Undone</span>}
                </p>
                <p className="text-xs text-muted-foreground">
                  {dayName.format(new Date(c.at))} · {c.why}
                </p>
              </li>
            ))}
          </ul>
        )}
        {yes && (
          <p className="text-xs text-muted-foreground">
            Yes this week: <span className="font-semibold text-foreground">{yes.pct}%</span>
            {yes.diff !== null && yes.diff !== 0 && (
              <span className={cn("ml-1.5", yes.diff > 0 ? "text-good" : "text-bad")}>
                {yes.diff > 0 ? "+" : ""}
                {yes.diff} pts
              </span>
            )}
          </p>
        )}
      </CardContent>
    </Card>
  );
}
