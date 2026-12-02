"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  Clapperboard,
  Clock,
  Film,
  FolderOpen,
  LayoutDashboard,
  Megaphone,
  Settings,
  SlidersHorizontal,
  Sparkles,
  Upload,
  Wand2,
  Workflow,
} from "lucide-react";
import { CampaignSwitcher } from "@/components/CampaignSwitcher";
import { api } from "@/lib/api";
import { DEMO, demoFetch } from "@/lib/demo";
import { cn, SUMMARY_CHANGED, usd } from "@/lib/utils";
import { stepCount, submitDeadline, type ClipStep } from "@/lib/steps";
import type { CampaignProfile, CampaignSummary } from "@/lib/types";

// Den valda kampanjens delar (beslut 12). Projekten nås från Create clips; sidorna finns kvar.
const LINKS = [
  { href: "/", label: "Overview", icon: LayoutDashboard, also: ["/projects", "/runs"] },
  { href: "/create", label: "Create clips", icon: Wand2, also: [] },
  { href: "/queue", label: "Clips", icon: Film, also: [] },
  { href: "/learning", label: "Learning", icon: Sparkles, also: [] },
  { href: "/material", label: "Material", icon: FolderOpen, also: [] },
  { href: "/setup", label: "Campaign setup", icon: SlidersHorizontal, also: [] },
];

// Längst ner (beslut 13). Bevakning nås från Campaigns.
const APP_LINKS = [
  { href: "/campaigns", label: "Campaigns", icon: Megaphone, also: ["/scout"] },
  { href: "/uploads", label: "Uploads", icon: Upload, also: [] },
  { href: "/settings", label: "Settings", icon: Settings, also: [] },
  { href: "/how-it-works", label: "How it works", icon: Workflow, also: [] },
];

// Stegen i Klippen, med samma färger som statusen i klippraden. Posted har ingen siffra.
const STEPS: { step: ClipStep | "postade"; label: string; tone: string }[] = [
  { step: "granska", label: "To review", tone: "bg-amber-500/20 text-amber-200" },
  { step: "posta", label: "Ready to post", tone: "bg-sky-500/20 text-sky-200" },
  { step: "skicka-in", label: "Submit", tone: "bg-violet-500/25 text-violet-200" },
  { step: "postade", label: "Posted", tone: "" },
];

/** Sammanfattningen för en kampanj, eller hela appen när ingen är vald. api.ts är låst till etapp 4, därför en egen hämtning. */
function fetchSummary(profile: string | null): Promise<CampaignSummary> {
  const path = profile ? `/campaign/summary?profile=${encodeURIComponent(profile)}` : "/campaign/summary";
  if (DEMO) return demoFetch<CampaignSummary>(path);
  return fetch(`/api${path}`).then((res) => {
    if (!res.ok) throw new Error(`summary ${res.status}`);
    return res.json() as Promise<CampaignSummary>;
  });
}

const gb = new Intl.NumberFormat("en-US", { maximumFractionDigits: 1 });

export function isActive(pathname: string, href: string, also: string[] = []): boolean {
  if (href === "/") return pathname === "/" || also.some((p) => pathname.startsWith(p));
  return [href, ...also].some((p) => pathname.startsWith(p));
}

function Meter({ label, pct, tone, detail, className }: {
  label: string; pct: number; tone: "good" | "warn" | "bad"; detail?: string; className?: string;
}) {
  return (
    <div className={cn("min-w-0 text-xs text-muted-foreground", className)}>
      {/* Smal skärm: en rad med … Bred skärm: hela texten, radbruten. */}
      <span className="block truncate md:overflow-visible md:whitespace-normal">{label}</span>
      {detail && <span className="mt-0.5 block text-[11px] tabular-nums opacity-80">{detail}</span>}
      <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-line">
        <div
          className={cn("h-full rounded-full", { good: "bg-good", warn: "bg-warn", bad: "bg-bad" }[tone])}
          style={{ width: `${Math.max(2, Math.min(pct, 100))}%` }}
        />
      </div>
    </div>
  );
}

/** Menyns data: antal per status, budget och disk, och minuter kvar för Skicka in. */
function useNavSummary(pathname: string, profile: string | null) {
  const [summary, setSummary] = useState<CampaignSummary | null>(null);
  // När den första väntande länken måste vara inskickad i Content Rewards, i ms. null: inget väntar.
  const [deadline, setDeadline] = useState<number | null>(null);
  const [now, setNow] = useState(() => Date.now());

  // Läs om vid varje sidbyte och när ett klipp ändras, så att antal, klocka, budget och disk följer med.
  useEffect(() => {
    const load = () =>
      fetchSummary(profile)
        .then((s) => {
          setSummary(s);
          setNow(Date.now());
          if (!profile || !s.counts.postad) return setDeadline(null);
          return api.campaign.clips
            .list({ status: "postad" })
            .then((clips) => setDeadline(submitDeadline(clips.filter((c) => c.profile === profile))));
        })
        .catch(() => setSummary(null));
    load();
    window.addEventListener(SUMMARY_CHANGED, load);
    return () => window.removeEventListener(SUMMARY_CHANGED, load);
  }, [pathname, profile]);

  // Klockan räknar ner medan något väntar.
  useEffect(() => {
    if (deadline == null) return;
    const timer = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(timer);
  }, [deadline]);

  return { summary, minutesLeft: deadline != null ? Math.ceil((deadline - now) / 60_000) : 0 };
}

type Tone = "good" | "warn" | "bad";

const toneFor = (value: number, bad: (v: number) => boolean, warn: (v: number) => boolean): Tone =>
  bad(value) ? "bad" : warn(value) ? "warn" : "good";

/** Budgeten som text, stapel och färg. Berget sparas med syftet transkribering; allt annat är Claude. */
function budgetMeter(budget: CampaignSummary["budget"]) {
  if (!budget) return null;
  const bergetUsd = budget.by_purpose?.transkribering?.usd ?? 0;
  const pct = budget.month_cap_usd > 0 ? (budget.month_usd / budget.month_cap_usd) * 100 : 0;
  return {
    spent: `${usd.format(budget.month_usd)} of ${usd.format(budget.month_cap_usd)}`,
    split: `Berget ${usd.format(bergetUsd)}, Claude ${usd.format(budget.month_usd - bergetUsd)}`,
    pct,
    tone: toneFor(pct, (p) => p >= 90, (p) => p >= 70),
  };
}

/** Disken som text, stapel och färg. Stapeln visar ledigt utrymme: nästan tom betyder lite ledigt. */
function diskMeter(disk: CampaignSummary["disk"]) {
  if (!disk) return null;
  return {
    off: disk.connected === false,
    problem: disk.problem || "The SSD is not connected.",
    label: `Disk free: ${gb.format(disk.free_gb)} GB`,
    pct: disk.total_gb > 0 ? (disk.free_gb / disk.total_gb) * 100 : 0,
    tone: toneFor(disk.free_gb, (g) => g < 20, (g) => g < 50),
  };
}

// Bred skärm: längst ner i kolumnen, med hela texten. Smal skärm: en rad under menyn.
const METER_LAYOUT = {
  wide: { prefix: "Cost this month: ", split: true, budget: undefined, disk: undefined, alert: "rounded-lg border border-[#4d1d1d] bg-[#1c0f10] px-2.5 py-2" },
  compact: { prefix: "Cost: ", split: false, budget: "flex-1", disk: "shrink-0", alert: "flex-1" },
};

/** Budget och disk. Smal skärm: raden under menyn står inte fast. */
function Meters({ summary, compact }: { summary: CampaignSummary; compact?: boolean }) {
  const budget = budgetMeter(summary.budget);
  const disk = diskMeter(summary.disk);
  const layout = METER_LAYOUT[compact ? "compact" : "wide"];
  return (
    <>
      {budget && (
        <Meter
          className={layout.budget}
          label={layout.prefix + budget.spent}
          detail={layout.split ? budget.split : undefined}
          pct={budget.pct}
          tone={budget.tone}
        />
      )}
      {disk?.off && (
        <p role="alert" className={cn("text-xs text-[#fca5a5]", layout.alert)}>
          {disk.problem}
        </p>
      )}
      {disk && !disk.off && <Meter className={layout.disk} label={disk.label} pct={disk.pct} tone={disk.tone} />}
    </>
  );
}

function CountBadge({ n, tone }: { n: number; tone: string }) {
  if (n <= 0) return null;
  return <span className={cn("rounded-full px-1.5 text-xs font-medium tabular-nums", tone)}>{n}</span>;
}

function SubmitClock({ minutesLeft }: { minutesLeft: number }) {
  if (minutesLeft <= 0) return null;
  return (
    <span
      data-submit-clock
      title="Minutes left before Content Rewards stops accepting the first waiting link"
      className="inline-flex items-center gap-0.5 text-[11px] text-violet-200 tabular-nums"
    >
      <Clock className="size-3" aria-hidden />
      {minutesLeft} min
    </span>
  );
}

/** Siffrorna per steg i Klippen. Smal skärm: i punkten. Bred skärm: ett steg per rad, med länk till fliken. */
function StepCounts({ count, minutesLeft, list }: { count: (step: ClipStep) => number; minutesLeft: number; list?: boolean }) {
  if (!list) {
    return (
      <span className="flex items-center gap-1 md:hidden" aria-hidden>
        {STEPS.map(({ step, tone }) => step !== "postade" && <CountBadge key={step} n={count(step)} tone={tone} />)}
        <SubmitClock minutesLeft={minutesLeft} />
      </span>
    );
  }
  return (
    <ul aria-label="Clips per step" className="mt-0.5 mb-1 hidden space-y-0.5 pl-8 md:block">
      {STEPS.map(({ step, label, tone }) => (
        <li key={step}>
          <Link
            href={`/queue?tab=${step}`}
            className="flex items-center gap-2 rounded-md px-2 py-1 text-[13px] text-muted-foreground hover:bg-panel hover:text-foreground"
          >
            <span className="flex-1">{label}</span>
            {step === "skicka-in" && <SubmitClock minutesLeft={minutesLeft} />}
            {step !== "postade" && <CountBadge n={count(step)} tone={tone} />}
          </Link>
        </li>
      ))}
    </ul>
  );
}

function NavLink({ href, label, icon: Icon, active, children }: {
  href: string;
  label: string;
  icon: typeof Film;
  active: boolean;
  children?: React.ReactNode;
}) {
  return (
    <Link
      href={href}
      aria-current={active ? "page" : undefined}
      className={cn(
        "flex items-center gap-2 rounded-lg px-2.5 py-2 text-sm whitespace-nowrap text-muted-foreground transition-colors hover:text-foreground",
        "aria-[current=page]:bg-panel aria-[current=page]:text-foreground focus-visible:outline-2 focus-visible:outline-brand"
      )}
    >
      <Icon className="size-4 shrink-0" aria-hidden />
      <span className="md:flex-1">{label}</span>
      {children}
    </Link>
  );
}

/** profiles och selected kommer från servern (layout.tsx), så att menyn och sidan visar samma kampanj. */
export function SiteNav({ profiles, selected }: { profiles: CampaignProfile[] | null; selected: string | null }) {
  const pathname = usePathname();
  const { summary, minutesLeft } = useNavSummary(pathname, selected);
  // Utan vald kampanj visas inga siffror: de vore hela appens.
  const count = (step: ClipStep) => (summary && selected ? stepCount(summary.counts, step) : 0);

  return (
    // Kolumnen går hela sidans höjd och ritar kanten; menyn i den står fast i fönstret.
    <div className="contents md:block md:border-r md:border-line">
      {/* Smal skärm: växlaren och en rad som rullar i sidled, fast överst. Bred skärm: kolumnen till vänster. */}
      <aside className="sticky top-0 z-30 border-b border-line bg-background md:flex md:h-screen md:flex-col md:gap-1 md:overflow-y-auto md:border-b-0 md:px-3.5 md:py-5">
        <Link
          href="/"
          aria-label="Clips, to Overview"
          className="hidden shrink-0 items-center gap-2 px-2 pb-4 text-lg font-bold tracking-tight md:flex"
        >
          <Clapperboard className="size-5 text-brand" aria-hidden />
          <span>Clips</span>
        </Link>
        <CampaignSwitcher profiles={profiles} selected={selected} />
        <div className="flex items-center gap-1 overflow-x-auto px-2 py-1.5 [scrollbar-width:none] md:block md:overflow-visible md:p-0">
          <nav aria-label="Campaign menu" className="flex gap-0.5 md:flex-col md:gap-1">
            {LINKS.map(({ href, label, icon, also }) => (
              <div key={href} className="shrink-0">
                <NavLink href={href} label={label} icon={icon} active={isActive(pathname, href, also)}>
                  {href === "/queue" && <StepCounts count={count} minutesLeft={minutesLeft} />}
                </NavLink>
                {href === "/queue" && <StepCounts count={count} minutesLeft={minutesLeft} list />}
              </div>
            ))}
          </nav>
          <span className="mx-1 h-5 w-px shrink-0 bg-line md:hidden" aria-hidden />
          <nav aria-label="App menu" className="flex gap-0.5 md:hidden">
            {APP_LINKS.map(({ href, label, icon, also }) => (
              <NavLink key={href} href={href} label={label} icon={icon} active={isActive(pathname, href, also)} />
            ))}
          </nav>
        </div>

        <div className="mt-auto hidden space-y-4 border-t border-line pt-3 md:block">
          <nav aria-label="App menu" className="flex flex-col gap-1">
            {APP_LINKS.map(({ href, label, icon, also }) => (
              <NavLink key={href} href={href} label={label} icon={icon} active={isActive(pathname, href, also)} />
            ))}
          </nav>
          {summary && (
            <div className="space-y-4 border-t border-line px-2.5 pt-4">
              <Meters summary={summary} />
            </div>
          )}
        </div>
      </aside>

      {/* Smal skärm: budget och disk på en rad under menyn. Den står inte fast, så den rullar bort. */}
      {summary && (
        <div data-meters-mobile className="flex gap-4 border-b border-line px-4 py-2 md:hidden">
          <Meters summary={summary} compact />
        </div>
      )}
    </div>
  );
}
