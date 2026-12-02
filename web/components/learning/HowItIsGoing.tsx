import Link from "next/link";
import type { CampaignLearning } from "@/lib/types";
import { BarChart, HorizontalBars } from "./Charts";
import { goingNumbers, GOAL_VIEWS, viewsPerWeek } from "./numbers";
import { CARD, dateText, Empty, num, POSTED_HREF, Section } from "./shared";

const compact = new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 });
const pctText = (pct: number | null) => (pct == null ? "–" : `${Math.round(pct)}%`);

/** Fyra tal, två veckodiagram (ja-andel och visningar), återskapade klipp och nej-orsakerna som staplar. */
export function HowItIsGoing({ learning }: { learning: CampaignLearning }) {
  const n = goingNumbers(learning);
  const weeks = learning.yes_rate_weeks;
  const tiles: [string, string, string?][] = [
    [pctText(n.yesPct), "Yes this week", n.yesDiff == null ? undefined : `${n.yesDiff >= 0 ? "+" : ""}${Math.round(n.yesDiff)} pts`],
    [num.format(n.posted), "Clips posted"],
    [num.format(n.views), "Views, all posts"],
    [`${n.reached} of ${n.withViews}`, `Reached ${num.format(GOAL_VIEWS)} views`],
  ];
  return (
    <Section id="going" title="How it is going" hint="Your yes and no, views and why clips were rejected.">
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {tiles.map(([value, label, diff]) => (
          <div key={label} className="rounded-2xl border border-line bg-panel px-4 py-3">
            <p data-going={label} className="text-2xl font-bold tabular-nums">
              {value}
            </p>
            <p className="text-xs text-muted-foreground">
              {label}{" "}
              {diff && <span className={diff.startsWith("-") ? "text-bad" : "text-good"}>{diff}</span>}
            </p>
          </div>
        ))}
      </div>
      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <YesChart weeks={weeks} recreated={learning.recreated} />
        <ViewsChart weeks={viewsPerWeek(learning.views, weeks.map((w) => w.week))} />
      </div>
      <div className={`${CARD} mt-4`}>
        <h3 className="text-[13px] font-medium">Why clips were rejected</h3>
        <p className="mb-3 text-xs text-muted-foreground">Your reasons when you said no. The app uses them next time it picks.</p>
        {learning.reject_reasons.length ? (
          <HorizontalBars rows={learning.reject_reasons.map((r) => ({ name: r.reason, value: r.count }))} label="Why clips were rejected" />
        ) : (
          <Empty>No reasons yet. Pick a reason when you reject a clip.</Empty>
        )}
      </div>
    </Section>
  );
}

/** Andelen ja per vecka, med antalet ja och nej under varje stapel. */
function YesChart({ weeks, recreated }: { weeks: CampaignLearning["yes_rate_weeks"]; recreated: CampaignLearning["recreated"] }) {
  const answered = weeks.some((w) => w.yes + w.no > 0);
  const bars = weeks.map((w) => ({
    key: w.week,
    label: dateText(w.week),
    value: w.yes_pct ?? 0,
    text: pctText(w.yes_pct),
    sub: `${w.yes}/${w.no} yes/no`,
  }));
  return (
    <div className={CARD}>
      <h3 className="text-[13px] font-medium">Yes per week (last 8 weeks)</h3>
      <p className="mb-2 text-xs text-muted-foreground">Share of clips you approved. Under each bar: yes and no.</p>
      {answered ? (
        <BarChart bars={bars} label="Yes per week" color="fill-good" max={100} />
      ) : (
        <Empty>No clips approved or rejected in the last 8 weeks.</Empty>
      )}
      {recreated ? (
        <p className="mt-2 text-xs text-muted-foreground">
          Recreated clips (not counted above): {recreated.made} made, {recreated.yes} yes, {recreated.rejected} rejected
        </p>
      ) : null}
    </div>
  );
}

/** Visningarna per vecka inläggen kom ut, och länken till Posted. */
function ViewsChart({ weeks }: { weeks: { week: string; views: number }[] }) {
  const bars = weeks.map((w) => ({ key: w.week, label: dateText(w.week), value: w.views, text: compact.format(w.views) }));
  return (
    <div className={CARD}>
      <div className="flex items-baseline justify-between gap-3">
        <h3 className="text-[13px] font-medium">Views per week</h3>
        <Link href={POSTED_HREF} className="text-sm underline underline-offset-4">
          Open posted clips
        </Link>
      </div>
      <p className="mb-2 text-xs text-muted-foreground">All posts in this campaign, by the week they were posted.</p>
      {weeks.some((w) => w.views > 0) ? <BarChart bars={bars} label="Views per week" color="fill-brand" /> : <Empty>No views yet.</Empty>}
    </div>
  );
}
