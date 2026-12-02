"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { AppLearned, TopClips } from "@/components/overview/OverviewLearning";
import { AnalyticsFormLink, itemName, STEP_TEXT, type CampaignInfo } from "@/components/PostedList";
import { api } from "@/lib/api";
import { overviewApi, type CampaignOverviewSummary } from "@/lib/overviewApi";
import { POSTED, rowsOf, rowStatus, todoItems, type Step, type TodoItem } from "@/lib/statistik";
import { countByStatus, stepCount } from "@/lib/steps";
import { cn } from "@/lib/utils";
import type { CampaignClip, CampaignLearning, CampaignProfileDetail, ProfileChanges } from "@/lib/types";

const usd = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
const count = new Intl.NumberFormat("en-US");
const monthName = new Intl.DateTimeFormat("en-US", { month: "short", year: "2-digit" });
const dayName = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric" });

interface Bar {
  key: string;
  label: string;
  value: number;
  text: string;
}

/** Staplar i SVG, med värdet ovanför varje stapel. Samma ritning för månader och veckor. */
function BarChart({ bars, label }: { bars: Bar[]; label: string }) {
  const top = Math.max(...bars.map((b) => b.value), 0);
  const H = 120;
  const bar = 34;
  const gap = 18;
  const width = bars.length * (bar + gap);
  return (
    <svg role="img" aria-label={label} viewBox={`0 0 ${width} ${H + 40}`} className="h-44 max-w-full" style={{ width }}>
      {bars.map((b, i) => {
        const h = top > 0 ? Math.max(2, (b.value / top) * H) : 2;
        const x = i * (bar + gap) + gap / 2;
        return (
          <g key={b.key} data-bar={b.key}>
            <rect x={x} y={18 + H - h} width={bar} height={h} rx={5} className={b.value > 0 ? "fill-brand" : "fill-line"} />
            <text x={x + bar / 2} y={12 + H - h} textAnchor="middle" className="fill-foreground text-[10px] tabular-nums">
              {b.text}
            </text>
            <text x={x + bar / 2} y={H + 34} textAnchor="middle" className="fill-muted-foreground text-[10px]">
              {b.label}
            </text>
          </g>
        );
      })}
    </svg>
  );
}

function ChartCard({ title, hint, empty, children }: { title: string; hint: string; empty: boolean; children: React.ReactNode }) {
  return (
    <div className="rounded-2xl border border-line bg-panel p-4">
      <p className="text-[13px] text-muted-foreground">{title}</p>
      <p className="mb-2 text-xs text-muted-foreground">{hint}</p>
      {empty ? (
        <p className="py-10 text-center text-sm text-muted-foreground">No views yet.</p>
      ) : (
        <div className="overflow-x-auto">{children}</div>
      )}
    </div>
  );
}

type Earnings = NonNullable<CampaignOverviewSummary["earnings"]>;

/** Intjänat, utbetalt och klipp över minimigränsen, med månadsstapeln. Flyttad från Stats. */
function EarningsCards({ earnings }: { earnings: Earnings }) {
  // Per klipp är beloppet 0 under kampanjens minsta visningar.
  const over = earnings.per_clip.filter((c) => c.usd > 0).length;
  const cards: [string, string, string][] = [
    ["Estimated earnings", usd.format(earnings.estimated_usd), "Views times the campaign's rate, with the cap per clip."],
    ["Paid out", usd.format(earnings.paid_usd), "Posts with status Paid: the amount in Paid, or the estimate when the amount is missing."],
    ["Clips above minimum views", `${over} of ${earnings.per_clip.length}`, "Only these clips earn money."],
  ];
  const months = earnings.by_month.slice(-12).map((m) => {
    const [y, mo] = m.month.split("-").map(Number);
    return { key: m.month, label: monthName.format(new Date(y, mo - 1, 1)), value: m.usd, text: usd.format(m.usd) };
  });
  return (
    <section aria-label="Earnings" className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.3fr)]">
      <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-1">
        {cards.map(([label, value, hint]) => (
          <div key={label} className="rounded-2xl border border-line bg-panel px-4 py-3">
            <p className="text-[13px] text-muted-foreground">{label}</p>
            <p data-earning={label} className="text-2xl font-bold tabular-nums">
              {value}
            </p>
            <p className="text-xs text-muted-foreground">{hint}</p>
          </div>
        ))}
      </div>
      <ChartCard title="Estimated earnings per month" hint="Per month the clip was made." empty={months.length === 0}>
        <BarChart bars={months} label="Estimated earnings per month" />
      </ChartCard>
    </section>
  );
}

function WeekChart({ weeks }: { weeks: { week: string; views: number }[] }) {
  const bars = weeks.map((w) => {
    const [y, m, d] = w.week.split("-").map(Number);
    return { key: w.week, label: dayName.format(new Date(y, m - 1, d)), value: w.views, text: count.format(w.views) };
  });
  return (
    <ChartCard title="Views per week" hint="All posts in this campaign, summed per week (the date is the Monday)." empty={!weeks.some((w) => w.views > 0)}>
      <BarChart bars={bars} label="Views per week" />
    </ChartCard>
  );
}

interface FlowStep {
  label: string;
  value: number;
  href: string;
  /** Något väntar på Robin i steget. */
  waiting: boolean;
}

/** Flödet från material till visningar. Varje steg leder till rätt del. */
function Flow({ steps }: { steps: FlowStep[] }) {
  return (
    <nav aria-label="Flow" className="grid grid-cols-2 gap-2 sm:grid-cols-5">
      {steps.map((step) => (
        <Link
          key={step.label}
          href={step.href}
          data-flow={step.label}
          className={cn(
            "rounded-xl border border-line bg-panel px-4 py-3 transition-colors hover:bg-muted",
            step.waiting && "border-warn/60 shadow-[inset_0_-3px_0_var(--color-warn)]"
          )}
        >
          <span className="block text-2xl font-semibold tabular-nums">{count.format(step.value)}</span>
          <span className="block text-xs text-muted-foreground">{step.label}</span>
          {step.waiting && <span className="mt-1 block text-xs text-warn">Waiting on you</span>}
        </Link>
      ))}
    </nav>
  );
}

/** Länken för en punkt: raden i Posted, eller Ready to post. */
const todoHref = (item: TodoItem) => (item.rowId ? `/queue?tab=postade#${item.rowId}` : "/queue?tab=posta");

function TodoCard({ items, toReview, info, now }: { items: TodoItem[]; toReview: number; info?: CampaignInfo; now: number }) {
  const here = items.filter((i) => i.step !== "posta");
  const toPost = items.length - here.length;
  const empty = items.length === 0 && toReview === 0;
  return (
    <Card>
      <CardHeader>
        <CardTitle>To do</CardTitle>
        <CardDescription>What waits on you in this campaign. Press an item to go there.</CardDescription>
      </CardHeader>
      <CardContent>
        {empty ? (
          <p className="text-sm text-muted-foreground">Nothing to do right now.</p>
        ) : (
          <ul className="divide-y divide-line text-sm" aria-label="To do">
            {toReview > 0 && (
              <li className="py-2.5">
                <Link href="/queue?tab=granska" className="underline-offset-4 hover:underline" data-todo="granska">
                  <span className="font-medium">Review {toReview === 1 ? "1 clip" : `${count.format(toReview)} clips`}.</span>
                  <span className="block text-muted-foreground">Say yes or no in To review.</span>
                </Link>
              </li>
            )}
            {toPost > 0 && (
              <li className="py-2.5">
                <Link href="/queue?tab=posta" className="underline-offset-4 hover:underline" data-todo="posta">
                  <span className="font-medium">
                    {toPost === 1 ? "1 approved clip is waiting" : `${toPost} approved clips are waiting`} in Ready to post.
                  </span>
                  <span className="block text-muted-foreground">Post them and save the link.</span>
                </Link>
              </li>
            )}
            {here.map((item) => (
              <li key={item.key} className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 py-2.5">
                <Link href={todoHref(item)} data-todo={item.step} className="min-w-0 flex-1 basis-60 underline-offset-4 hover:underline">
                  <span className="font-medium">{itemName(item)}</span>
                  <span className="block text-muted-foreground">{STEP_TEXT[item.step as Exclude<Step, "posta">](item, now)}</span>
                </Link>
                {item.step === "analytics_inskickad" && <AnalyticsFormLink profile={item.clip.profile} info={info} />}
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}

interface Data {
  summary: CampaignOverviewSummary | null;
  clips: CampaignClip[];
  detail: CampaignProfileDetail | null;
  /** Antal källor i Material. null: gick inte att läsa. */
  material: number | null;
  /** null: gick inte att läsa. */
  learning: CampaignLearning | null;
  changes: ProfileChanges | null;
}

/** Allt Overview visar för kampanjen. Bara klippen måste gå att läsa; resten är extra. */
function useOverview(profile: string) {
  const [data, setData] = useState<Data | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [clips, summary, detail, material, learning, changes] = await Promise.all([
        api.campaign.profileClips(profile),
        overviewApi.summary(profile).catch(() => null),
        api.campaign.profile.get(profile).catch(() => null),
        api.campaign.material(profile).then((m) => m.length).catch(() => null),
        api.campaign.profile.learning(profile).catch(() => null),
        api.campaign.profile.changes(profile).catch(() => null),
      ]);
      setData({ clips, summary, detail, material, learning, changes });
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load the overview");
    } finally {
      setLoading(false);
    }
  }, [profile]);

  useEffect(() => {
    load();
  }, [load]);
  return { data, error, loading, load };
}

function Header({ profile, detail, loading, onRefresh }: { profile: string; detail: CampaignProfileDetail | null; loading: boolean; onRefresh: () => void }) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-4">
      <div className="min-w-0">
        <h1 className="text-3xl font-bold tracking-tight">{detail?.streamer || profile}</h1>
        {detail && (
          <p className="mt-1.5 text-muted-foreground">
            {detail.campaign} · {detail.active ? "On" : "Off"}
            {detail.channel ? ` · twitch.tv/${detail.channel}` : ""}
          </p>
        )}
      </div>
      <Button variant="outline" onClick={onRefresh} disabled={loading}>
        <RefreshCw className={loading ? "animate-spin" : undefined} aria-hidden />
        Refresh
      </Button>
    </div>
  );
}

/** Overview för den valda kampanjen: flödet, visningar per vecka, toppklipp, Att göra, vad appen lärt sig och intjänat. */
export function CampaignOverview({ profile }: { profile: string }) {
  const { data, error, loading, load } = useOverview(profile);
  const [now] = useState(() => Date.now());

  const clips = data?.clips ?? [];
  const counts = countByStatus(clips);
  const toReview = stepCount(counts, "granska");
  const ready = stepCount(counts, "posta");
  const posted = rowsOf(clips).filter((r) => POSTED.includes(rowStatus(r)));
  const views = clips.filter((c) => POSTED.includes(c.status)).reduce((sum, c) => sum + (c.views ?? 0), 0);
  const items = todoItems(clips, now);
  const detail = data?.detail ?? null;
  const info = detail ? { streamer: detail.streamer, analyticsForm: detail.links?.analytics_form ?? null } : undefined;

  const steps: FlowStep[] = [
    { label: "Streams and videos", value: data?.material ?? 0, href: "/material", waiting: false },
    { label: "To review", value: toReview, href: "/queue?tab=granska", waiting: toReview > 0 },
    { label: "Ready to post", value: ready, href: "/queue?tab=posta", waiting: ready > 0 },
    { label: "Posted", value: posted.length, href: "/queue?tab=postade", waiting: items.some((i) => i.step !== "posta") },
    { label: "Views", value: views, href: "/queue?tab=postade", waiting: false },
  ];

  return (
    <main className="w-full max-w-[1180px] space-y-6 px-4 py-6 sm:px-6 md:px-11 md:py-9">
      <Header profile={profile} detail={detail} loading={loading} onRefresh={load} />
      {error && (
        <div role="alert" className="flex flex-wrap items-center justify-between gap-3 rounded-lg bg-destructive/5 p-4 text-sm text-destructive">
          <span>{error}</span>
          <Button size="sm" variant="outline" onClick={load}>
            Try again
          </Button>
        </div>
      )}
      {!data && !error && <p className="text-sm text-muted-foreground">Loading the overview…</p>}
      {data && (
        <>
          <Flow steps={steps} />
          <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)]">
            <div className="min-w-0 space-y-4">
              <WeekChart weeks={data.summary?.views_by_week ?? []} />
              <TopClips learning={data.learning} />
            </div>
            <div className="min-w-0 space-y-4">
              <TodoCard items={items} toReview={toReview} info={info} now={now} />
              <AppLearned changes={data.changes} learning={data.learning} />
            </div>
          </div>
          {data.summary?.earnings && <EarningsCards earnings={data.summary.earnings} />}
        </>
      )}
    </main>
  );
}
