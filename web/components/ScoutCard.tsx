"use client";

import Link from "next/link";
import { ExternalLink, EyeOff, TriangleAlert } from "lucide-react";
import { Button, buttonVariants } from "@/components/ui/button";
import { CreatorOverride, CreatorQuestions, OrganizerControls } from "@/components/ScoutCreator";
import { cn, usd } from "@/lib/utils";
import type { CampaignProfile, ScoutCampaign } from "@/lib/types";

const dollars = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 0 });
const views = new Intl.NumberFormat("en-US");
const points = new Intl.NumberFormat("en-US", { maximumFractionDigits: 1 });

const PLATFORM: Record<string, string> = { tiktok: "TikTok", youtube: "YouTube", instagram: "Instagram" };

/** 65 eller mer är en extra bra kampanj, samma gräns som notisen på Macen. */
export function scoutTone(score: number): string {
  if (score >= 65) return "text-good";
  if (score >= 50) return "text-warn";
  return "text-muted-foreground";
}

// Ny: yngre än 48 h. Äldre servrar utan ålder: serverns is_new.
const isNew = (c: ScoutCampaign) => (c.age_hours != null ? c.age_hours < 48 : c.is_new);

// Uppskattat (ingen prognos): avrundat som "about N days" i delen Budget lasts.
function daysLeft(days: number | null, estimated?: boolean): string {
  if (days == null) return "Unknown";
  if (days < 1) return "Under 1 day";
  const d = estimated ? Math.round(days) : Math.floor(days);
  const text = d === 1 ? "1 day" : `${d} days`;
  return estimated ? `About ${text}` : text;
}

function Tag({ children, tone }: { children: React.ReactNode; tone: string }) {
  return <span className={cn("rounded-md px-1.5 py-0.5 text-[11px] font-semibold", tone)}>{children}</span>;
}

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="mt-0.5 text-sm tabular-nums">{children}</dd>
    </div>
  );
}

const PLATFORM_ID: Record<string, string> = { tiktok: "tiktok", youtube: "youtube_shorts", instagram: "instagram_reels" };

/** Ny kampanj ifylld med det Bevakning vet: namn, betalning, plattformar och källa. */
export function newCampaignHref(c: ScoutCampaign): string {
  const query: Record<string, string> = { campaign: c.title, scout: c.ref };
  if (c.brand) query.streamer = c.brand;
  // Nämner kampanjen inte Twitch är materialet oftast egna filer, som trailers.
  if (!c.mentions_twitch) query.source = "local";
  if (c.rate_usd != null) query.cpm = String(c.rate_usd);
  if (c.min_views != null) query.min_views = String(c.min_views);
  if (c.max_payout_usd != null) query.max_payout = String(c.max_payout_usd);
  // Kampanjsidan i Content Rewards är länken som Exempelklipp och inskicket behöver.
  if (c.page_url && /^https:\/\/(www\.)?contentrewards\.com\//.test(c.page_url)) query.link = c.page_url;
  const platforms = c.platforms.map((p) => PLATFORM_ID[p]).filter(Boolean);
  if (platforms.length) query.platforms = platforms.join(",");
  return `/campaigns/new?${new URLSearchParams(query)}`;
}

const plain = (text: string) => text.toLowerCase().replace(/[^a-z0-9]+/g, "");

/** Kampanjen som redan är inlagd: samma ref, eller samma namn som i kampanjens profil. */
export function existingCampaign(c: ScoutCampaign, campaigns: CampaignProfile[] | null): CampaignProfile | undefined {
  const title = plain(c.title);
  return campaigns?.find((p) => {
    if (p.scout_ref) return p.scout_ref === c.ref;
    const name = plain(p.campaign);
    return title.length >= 8 && name.length >= 8 && (name.includes(title) || title.includes(name));
  });
}

// country_note: plattformar som inte betalar för visningar från Robins land, eller null.
// Flytta fältet till ScoutCampaign i lib/types.ts senare.
type WithCountry = ScoutCampaign & { country_note?: string | null };

/** Syns utan att Varför öppnas: Robin postar mest på TikTok, och flaggade arrangörer. */
function Warning({ note, ...data }: { note?: string | null; "data-country-note"?: boolean; "data-flag"?: boolean }) {
  if (!note) return null;
  return (
    <p {...data} className="mt-2 flex items-start gap-1.5 rounded-lg border border-[#5a4416] bg-[#1b160b] px-2.5 py-1.5 text-[13px] text-warn">
      <TriangleAlert className="mt-0.5 size-3.5 shrink-0" aria-hidden />
      <span>{note}</span>
    </p>
  );
}

/** En kampanj i bevakningen: betyget stort till vänster, fakta i mitten, åtgärder till höger. */
export function ScoutCard({ campaign: c, onDismiss, busy, existing, onChanged }: {
  campaign: WithCountry;
  onDismiss: () => void;
  busy: boolean;
  /** Robin rättade kreatören eller arrangören: servern har räknat om betygen, läs om listan. */
  onChanged?: () => void;
  /** Kampanjen är redan inlagd under Kampanjer. */
  existing?: CampaignProfile;
}) {
  return (
    <article data-ref={c.ref} className="grid gap-4 rounded-2xl border border-line bg-panel p-5 md:grid-cols-[72px_minmax(0,1fr)_190px]">
      <p className="text-center md:pt-0.5" aria-label={`Score ${c.score} of 100`}>
        <span data-score className={cn("block text-4xl leading-none font-extrabold tabular-nums", scoutTone(c.score))}>
          {c.score}
        </span>
        <span className="text-[11px] text-muted-foreground">of 100</span>
      </p>

      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
          <h2 className="text-lg leading-snug font-semibold break-words">{c.title}</h2>
          {isNew(c) && <Tag tone="bg-brand text-white">New</Tag>}
          {c.mentions_twitch && <Tag tone="bg-[#2a1f4d] text-[#c4b5fd]">Twitch</Tag>}
          {existing && <Tag tone="bg-good/15 text-good">Already added</Tag>}
        </div>
        {c.brand && <p className="text-[13px] text-muted-foreground">{c.brand}</p>}
        <Warning data-flag note={c.flag} />
        <Warning data-country-note note={c.country_note} />

        <dl className="mt-3.5 grid grid-cols-2 gap-x-5 gap-y-3 sm:grid-cols-3 xl:grid-cols-5">
          <Fact label="Payment">
            {c.rate_usd != null ? <span className="whitespace-nowrap">{usd.format(c.rate_usd)} per 1,000</span> : "Unknown"}
            {c.net_rate_usd != null && <span className="block text-xs text-muted-foreground">netto {usd.format(c.net_rate_usd)}</span>}
          </Fact>
          <Fact label="Budget left">
            {c.budget_left_usd != null ? dollars.format(c.budget_left_usd) : "Unknown"}
            {c.budget_total_usd != null && (
              <span className="text-muted-foreground"> left of {dollars.format(c.budget_total_usd)}</span>
            )}
          </Fact>
          <Fact label="Minimum for payment">
            {c.min_views != null ? `${views.format(c.min_views)} views` : "No limit"}
          </Fact>
          <Fact label="Budget lasts">{daysLeft(c.drain_days, c.drain_estimated)}</Fact>
          <Fact label="Platforms">{c.platforms.map((p) => PLATFORM[p] ?? p).join(", ") || "Unknown"}</Fact>
        </dl>

        <details className="group mt-4">
          <summary className="cursor-pointer text-sm text-muted-foreground select-none hover:text-foreground">Why</summary>
          <ul className="mt-3 space-y-2.5">
            {c.parts.map((p) => (
              <li key={p.key} data-part={p.key} className="grid gap-x-4 gap-y-1 sm:grid-cols-[250px_minmax(0,1fr)]">
                <div>
                  <p className="flex justify-between gap-2 text-sm">
                    {p.label}
                    <span className="text-muted-foreground tabular-nums">
                      {points.format(p.points)} of {points.format(p.max)}
                    </span>
                  </p>
                  <div className="mt-1 h-1 overflow-hidden rounded-full bg-line">
                    <div className="h-full rounded-full bg-brand" style={{ width: `${p.max > 0 ? (p.points / p.max) * 100 : 0}%` }} />
                  </div>
                </div>
                <p className="text-[13px] text-muted-foreground">{p.fact}</p>
                {p.key === "creator" && <CreatorQuestions questions={p.details ?? []} />}
                {p.key === "creator" && c.creator_login && (
                  // key: nya värden från servern bygger om kontrollen, så att den inte visar ett gammalt state
                  <CreatorOverride
                    key={String(c.creator_override)}
                    login={c.creator_login}
                    override={c.creator_override ?? null}
                    onChanged={onChanged}
                  />
                )}
                {p.key === "proof" && (
                  <OrganizerControls key={JSON.stringify(c.organizer_experience ?? null)} campaign={c} onChanged={onChanged} />
                )}
              </li>
            ))}
          </ul>
        </details>
      </div>

      <div className="flex flex-col gap-1.5">
        {c.join_url && (
          <a href={c.join_url} target="_blank" rel="noreferrer" className={buttonVariants({ className: "h-9 justify-start" })}>
            <ExternalLink aria-hidden />
            Join
          </a>
        )}
        {c.page_url && (
          <a href={c.page_url} target="_blank" rel="noreferrer" className={buttonVariants({ variant: "outline", className: "h-9 justify-start" })}>
            <ExternalLink aria-hidden />
            Open the campaign
          </a>
        )}
        <Button variant="ghost" className="h-9 justify-start" disabled={busy} onClick={onDismiss}>
          <EyeOff aria-hidden />
          Hide
        </Button>
        {existing ? (
          <Link href={`/campaigns/${existing.name}`} className="px-2.5 pt-1 text-[13px] text-brand underline-offset-4 hover:underline">
            Open {existing.streamer || existing.name}
          </Link>
        ) : (
          <Link href={newCampaignHref(c)} className="px-2.5 pt-1 text-[13px] text-brand underline-offset-4 hover:underline">
            Add the campaign
          </Link>
        )}
      </div>
    </article>
  );
}

/** Litet kort för startsidan. */
export function ScoutMiniCard({ campaign: c }: { campaign: ScoutCampaign }) {
  return (
    <Link
      href="/campaigns?flik=nya"
      data-ref={c.ref}
      className="flex gap-3.5 rounded-2xl border border-line bg-panel p-4 transition-colors hover:border-[#3a3a44] focus-visible:outline-2 focus-visible:outline-brand"
    >
      <span className={cn("text-3xl leading-none font-extrabold tabular-nums", scoutTone(c.score))} aria-label={`Score ${c.score} of 100`}>
        {c.score}
      </span>
      <span className="min-w-0 space-y-0.5">
        <span className="flex items-center gap-1.5">
          <span className="line-clamp-2 text-sm leading-snug font-medium break-words">{c.title}</span>
          {isNew(c) && <Tag tone="shrink-0 bg-brand text-white">New</Tag>}
        </span>
        <span className="block truncate text-xs text-muted-foreground">
          {[c.brand, c.rate_usd != null && `${usd.format(c.rate_usd)} per 1,000`].filter(Boolean).join(", ")}
        </span>
      </span>
    </Link>
  );
}
