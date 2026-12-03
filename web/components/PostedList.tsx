"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { ChevronDown, ExternalLink } from "lucide-react";
import { Button, buttonVariants } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { CampaignStatusBadge, PLATFORM_LABEL, STATUS_LABEL, STATUS_ORDER } from "@/components/CampaignStatusBadge";
import { api } from "@/lib/api";
import { campaignLabel, hasCampaign } from "@/lib/campaignName";
import {
  buildPatch,
  changed,
  DEFAULT_FILTER,
  draftFrom,
  inScope,
  lengthGroups,
  matches,
  METRICS,
  minViewsOf,
  parseCount,
  parseFilter,
  POSTED,
  rowId,
  rowStatus,
  rowsOf,
  sortRows,
  STATS,
  stepFor,
  undoStatus,
  watchPctOfLength,
  type Draft,
  type Filter,
  type PatchBody,
  type Row,
  type Step,
  type TodoItem,
} from "@/lib/statistik";
import { cn, serverTime, SUMMARY_CHANGED } from "@/lib/utils";
import type { CampaignClip, CampaignStatus, ClipPostPatch } from "@/lib/types";

// Fliken Posted i Clips: postade inlägg med visningar, Paid och stegen. Flyttad hit från sidan Stats.

const usd = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
const count = new Intl.NumberFormat("en-US");
const percent = new Intl.NumberFormat("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const decimal = new Intl.NumberFormat("en-US", { maximumFractionDigits: 1 });
const date = new Intl.DateTimeFormat("en-US", { dateStyle: "medium" });
const DAY_MS = 86_400_000;

/** Klipp från Egna videor har vod_id upload (campaign/uploads_api.py). */
const UPLOAD = "upload";

/** Knapparna för stegen. Steget efter Inskickad heter Analytics inskickad i hela appen. */
export const STEP_LABEL = { inskickad: "Submitted", analytics_inskickad: "Analytics submitted", betald: "Paid" } as const;
type NextStep = keyof typeof STEP_LABEL;

const NEXT_STEPS: Partial<Record<CampaignStatus, NextStep[]>> = {
  postad: ["inskickad"],
  inskickad: ["analytics_inskickad", "betald"],
  analytics_inskickad: ["betald"],
};

/** Kampanjens namn och länken till analytics-formuläret, ur kampanjens data. */
export interface CampaignInfo {
  streamer: string;
  analyticsForm: string | null;
}

const link = "underline underline-offset-4 hover:text-foreground";

/** Knappen som öppnar kampanjens analytics-formulär, eller var länken läggs in när den saknas. */
export function AnalyticsFormLink({ profile, info }: { profile: string; info?: CampaignInfo }) {
  if (info?.analyticsForm) {
    return (
      <a href={info.analyticsForm} target="_blank" rel="noreferrer" className={buttonVariants({ size: "sm", variant: "outline" })}>
        Open the form
        <ExternalLink aria-hidden />
      </a>
    );
  }
  return (
    <span className="text-xs text-muted-foreground">
      The link to the analytics form is missing.{" "}
      <Link href={`/campaigns/${profile}`} className={link}>
        Add it on the campaign page
      </Link>
      .
    </span>
  );
}

const days = (from: string, now: number) => Math.max(1, Math.floor((now - serverTime(from)) / DAY_MS));
const viewsOf = (item: TodoItem) => count.format((item.post ?? item.clip).views ?? 0);

/** Vad Robin ska göra i steget, i ord. Steget posta görs i Att posta och har en egen punkt. */
export const STEP_TEXT: Record<Exclude<Step, "posta">, (item: TodoItem, now: number) => string> = {
  inskickad: () => `Submit the link in Content Rewards. Then press ${STEP_LABEL.inskickad}.`,
  visningar: () => "Fill in views, likes and comments.",
  analytics_inskickad: (item) =>
    `${viewsOf(item)} views. Fill in More metrics. Send a screen recording of the post's analytics in the analytics form. Then press ${STEP_LABEL.analytics_inskickad}.`,
  betald: () => `Fill in the amount when Whop has paid. Then press ${STEP_LABEL.betald}.`,
  visningar_igen: (item, now) =>
    `Fill in the views again. They changed ${days((item.post ?? item.clip).updated, now)} days ago. The campaign pays from ${count.format(item.minViews)}.`,
};

/** Klippets titel och var inlägget ligger, så att två inlägg för samma klipp går att skilja åt. */
export const itemName = ({ clip, post }: Row) => `${clip.title || "Untitled"}${post ? ` on ${PLATFORM_LABEL[post.platform]}` : ""}`;

const numberInput =
  "h-8 w-full text-right tabular-nums [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none [&::-webkit-outer-spin-button]:appearance-none";

/** Sparar raden: inlägget när det finns, annars klippet. Menyns siffror läses om efteråt. */
function useRowSave({ clip, post }: Row, onUpdate: (clip: CampaignClip) => void) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function run(action: () => Promise<CampaignClip>, failed: string) {
    setBusy(true);
    setError(null);
    try {
      onUpdate(await action());
      window.dispatchEvent(new Event(SUMMARY_CHANGED));
    } catch (err) {
      setError(err instanceof Error ? err.message : failed);
    } finally {
      setBusy(false);
    }
  }

  const send = (body: PatchBody) =>
    run(
      () => (post ? api.campaign.posts.patch(post.id, body as ClipPostPatch) : api.campaign.clips.patch(clip.id, body)),
      "Could not save"
    );

  async function remove() {
    if (!post || !window.confirm(`Remove the post on ${PLATFORM_LABEL[post.platform]}? The link and the numbers are deleted.`)) return;
    await run(() => api.campaign.posts.remove(post.id), "Could not remove the post");
  }

  return { busy, error, setError, send, remove };
}

/** Fälten på en rad: det som är skrivet, och vilket fält Att göra ska sätta markören i. */
interface FieldProps {
  row: Row;
  draft: Draft;
  setDraft: React.Dispatch<React.SetStateAction<Draft>>;
  busy: boolean;
  step: Step | null;
  /** Klippets id och plattform, så att en skärmläsare skiljer raderna åt. */
  label: string;
  onEnter: (e: React.KeyboardEvent) => void;
}

function RowTitle({ row, runId, streamer, error }: { row: Row; runId?: number; streamer?: string; error: string | null }) {
  const { clip, post } = row;
  const title = clip.title || "Untitled";
  return (
    <div className="min-w-0">
      <p className="font-medium leading-snug break-words">
        {runId ? (
          <Link href={`/runs/${runId}`} className="underline-offset-4 hover:underline">
            {title}
          </Link>
        ) : (
          title
        )}
      </p>
      <p className="mt-0.5 text-xs text-muted-foreground">
        {streamer ?? campaignLabel(clip.profile)} · {clip.vod_id === UPLOAD ? "Own video" : `VOD ${clip.vod_id}`}
      </p>
      <div className="mt-2 flex flex-wrap items-center gap-2 text-sm">
        {post && (
          <a href={post.url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 font-medium underline underline-offset-4">
            {PLATFORM_LABEL[post.platform]}
            <ExternalLink className="size-3.5" aria-hidden />
          </a>
        )}
        <CampaignStatusBadge status={rowStatus(row)} />
        {clip.campaign_off && (
          <span title="The campaign is turned off" className="rounded-full border border-line px-2 py-0.5 text-xs text-muted-foreground">
            Turned off
          </span>
        )}
        <span className="text-xs text-muted-foreground">
          {post ? `Posted ${date.format(serverTime(post.created))}` : `Clipped ${date.format(serverTime(clip.created))}`}
        </span>
      </div>
      {error && (
        <p role="alert" className="mt-2 text-xs text-destructive">
          {error}
        </p>
      )}
    </div>
  );
}

/** Engagemang i procent, rött under kampanjens krav. */
function Engagement({ row }: { row: Row }) {
  const value = (row.post ?? row.clip).engagement;
  const need = row.clip.engagement_min;
  if (value == null) return null;
  const low = need != null && value < need;
  return (
    <p className="mt-1.5 text-xs text-muted-foreground">
      Engagement{" "}
      <span className={cn("tabular-nums text-foreground", low && "font-medium text-destructive")}>{percent.format(value)} %</span>
      {low && ` (the campaign requires ${percent.format(need)} %)`}
    </p>
  );
}

/** De fyra talen och engagemanget. children: knappen Fler mått, direkt under engagemanget. */
function StatFields({ row, draft, setDraft, busy, step, label, onEnter, children }: FieldProps & { children?: React.ReactNode }) {
  const goto = step === "visningar" || step === "visningar_igen";
  return (
    <div className="mt-3 lg:mt-0">
      <div className="grid grid-cols-2 gap-x-3 gap-y-2 sm:grid-cols-4">
        {STATS.map(({ key, label: name }) => (
          <label key={key} className="space-y-1 text-xs text-muted-foreground">
            <span>{name}</span>
            <Input
              aria-label={`${name} for clip ${label}`}
              type="number"
              min="0"
              step="1"
              inputMode="numeric"
              value={draft[key]}
              data-goto={key === "views" && goto ? "" : undefined}
              onChange={(e) => setDraft((d) => ({ ...d, [key]: e.target.value }))}
              onKeyDown={onEnter}
              disabled={busy}
              className={numberInput}
            />
          </label>
        ))}
      </div>
      <Engagement row={row} />
      {children}
    </div>
  );
}

/** Uppskattad intäkt och, när inlägget är inskickat, fältet Betalt med vad Whop faktiskt betalade. */
function MoneyFields({ row, draft, setDraft, busy, step, label, onEnter, estimate }: FieldProps & { estimate?: number }) {
  const shown = row.post ? row.post.estimate_usd : estimate;
  return (
    <div className="mt-3 flex items-start gap-4 text-xs text-muted-foreground lg:mt-0 lg:block lg:space-y-2">
      <p className="space-y-1">
        Estimated
        <span data-estimate={row.clip.id} className="block text-sm leading-8 text-foreground tabular-nums lg:leading-normal">
          {shown == null ? "–" : usd.format(shown)}
        </span>
      </p>
      {row.post && row.post.status !== "postad" && (
        <label className="block w-32 space-y-1 lg:w-full">
          <span>Paid in US$</span>
          <Input
            aria-label={`Paid in US$ for clip ${label}`}
            inputMode="decimal"
            placeholder="e.g. 12.50"
            value={draft.paid}
            data-goto={step === "betald" ? "" : undefined}
            onChange={(e) => setDraft((d) => ({ ...d, paid: e.target.value }))}
            onKeyDown={onEnter}
            disabled={busy}
            className="h-8 w-full text-right tabular-nums"
          />
        </label>
      )}
    </div>
  );
}

/** Ja, Nej eller Okänt för Nådde gränsen på 7 dagar. */
function reachedText(reached?: boolean | null): string {
  if (reached == null) return "Unknown";
  return reached ? "Yes" : "No";
}

/** Värdena i Fler mått som Robin inte skriver själv. */
function MetricFacts({ row }: { row: Row }) {
  const { clip, post } = row;
  const pct = watchPctOfLength(post?.avg_watch_s, clip.length_s);
  const facts: [string, string][] = [
    ["Length (s)", clip.length_s == null ? "–" : decimal.format(clip.length_s)],
    ["Watch time as percent of length", pct == null ? "–" : `${decimal.format(pct)} %`],
    ["Reached the limit in 7 days", reachedText(post?.reached_min_7d)],
    ["Version", clip.version_of == null ? "Original" : `Version of #${clip.version_of}`],
  ];
  return (
    <dl className="mt-3 grid grid-cols-2 gap-x-3 gap-y-2 text-xs sm:grid-cols-4">
      {facts.map(([name, value]) => (
        <div key={name}>
          <dt className="text-muted-foreground">{name}</dt>
          <dd className="text-sm tabular-nums">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

const morePanelId = (row: Row) => `${rowId(row)}-matt`;

/** Knappen som öppnar och stänger Fler mått. Står under engagemanget, bara på en rad med inlägg. */
function MoreButton({ row, open, onToggle }: { row: Row; open: boolean; onToggle: () => void }) {
  if (!row.post) return null;
  return (
    <Button
      size="sm"
      variant="ghost"
      className="mt-1.5 -ml-2.5"
      aria-expanded={open}
      aria-controls={open ? morePanelId(row) : undefined}
      onClick={onToggle}
    >
      <ChevronDown className={cn("transition-transform", open && "rotate-180")} aria-hidden />
      More metrics
    </Button>
  );
}

/** Fler mått från TikTok Studio, under hela raden när den är öppen. Sparas som de andra fälten, med Spara, ett steg eller Enter. */
function MoreMetrics({ row, draft, setDraft, busy, step, label, onEnter, open }: FieldProps & { open: boolean }) {
  if (!open) return null;
  // Att göra vid Analytics inskickad sätter markören i första fältet.
  const goto = step === "analytics_inskickad";
  return (
    <div id={morePanelId(row)} className="mt-3 lg:col-span-4 lg:row-start-2 lg:mt-0">
      <div className="grid grid-cols-2 gap-x-3 gap-y-2 sm:grid-cols-5">
        {METRICS.map((metric) => (
          <label key={metric.key} className="space-y-1 text-xs text-muted-foreground">
            <span>{metric.label}</span>
            <Input
              aria-label={`${metric.label} for clip ${label}`}
              inputMode={metric.key === "saves" ? "numeric" : "decimal"}
              value={draft[metric.key]}
              data-goto={goto && metric.key === "avg_watch_s" ? "" : undefined}
              onChange={(e) => setDraft((d) => ({ ...d, [metric.key]: e.target.value }))}
              onKeyDown={onEnter}
              disabled={busy}
              className="h-8 w-full text-right tabular-nums"
            />
            {metric.key === "countries_pct" && row.clip.audience_countries && <span className="block">{row.clip.audience_countries}</span>}
          </label>
        ))}
      </div>
      <MetricFacts row={row} />
    </div>
  );
}

/**
 * Raderna där Fler mått är öppen, med rowId som nyckel. Ligger utanför raden: raden byggs om efter varje
 * sparning (nyckeln har updated), och panelen ska vara öppen kvar.
 */
function useMoreOpen() {
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const toggle = (id: string) => setOpen((o) => ({ ...o, [id]: !o[id] }));
  const show = (id: string) => setOpen((o) => ({ ...o, [id]: true }));
  return { open, toggle, show };
}
type MoreOpen = ReturnType<typeof useMoreOpen>;

function NotPosted({ status }: { status: CampaignStatus }) {
  return (
    <p className="mt-3 text-sm text-muted-foreground lg:mt-0">
      {status === "godkand" ? (
        <Link href="/queue?tab=posta" className={link}>
          Post the clip in Ready to post
        </Link>
      ) : (
        "Not posted."
      )}
    </p>
  );
}

function StepButton(props: { next: NextStep; primary: boolean; locked: boolean; minViews: number; busy: boolean; onClick: () => void }) {
  const { next, primary, locked, minViews, busy, onClick } = props;
  return (
    <div className="space-y-1">
      <Button
        size="sm"
        variant={primary ? "default" : "outline"}
        className="w-full"
        disabled={busy || locked}
        data-goto={primary ? "" : undefined}
        onClick={onClick}
      >
        {STEP_LABEL[next]}
      </Button>
      {locked && <p className="text-xs text-muted-foreground">Analytics opens at {count.format(minViews)} views.</p>}
    </div>
  );
}

/** Ett postat inlägg ångras genom att det tas bort; klippet blir godkänt igen när inget inlägg är kvar. */
function UndoButton({ row, busy, onSave, onRemove }: { row: Row; busy: boolean; onSave: (next: CampaignStatus) => void; onRemove: () => void }) {
  if (row.post?.status === "postad") {
    return (
      <Button size="sm" variant="ghost" disabled={busy} onClick={onRemove}>
        Remove
      </Button>
    );
  }
  const back = undoStatus(row);
  if (!back) return null;
  return (
    <Button size="sm" variant="ghost" disabled={busy} onClick={() => onSave(back)} title={`Back to ${STATUS_LABEL[back]}`}>
      Undo
    </Button>
  );
}

interface ActionProps {
  row: Row;
  step: Step | null;
  dirty: boolean;
  busy: boolean;
  /** Visningarna i fältet är under kampanjens minsta. */
  belowMin: boolean;
  info?: CampaignInfo;
  onSave: (next?: CampaignStatus) => void;
  onRemove: () => void;
}

function RowActions({ row, step, dirty, busy, belowMin, info, onSave, onRemove }: ActionProps) {
  return (
    <div className="mt-3 flex flex-wrap items-start gap-1.5 lg:mt-0 lg:flex-col lg:items-stretch">
      {dirty && (
        <Button size="sm" onClick={() => onSave()} disabled={busy}>
          Save
        </Button>
      )}
      {/* General har ingen Content Rewards: inga steg att skicka in, bara fälten för visningar. */}
      {(hasCampaign(row.clip.profile) ? (NEXT_STEPS[rowStatus(row)] ?? []) : []).map((next) => (
        <StepButton
          key={next}
          next={next}
          primary={next === step}
          locked={next === "analytics_inskickad" && belowMin}
          minViews={minViewsOf(row.clip)}
          busy={busy}
          onClick={() => onSave(next)}
        />
      ))}
      {step === "analytics_inskickad" && <AnalyticsFormLink profile={row.clip.profile} info={info} />}
      <UndoButton row={row} busy={busy} onSave={onSave} onRemove={onRemove} />
    </div>
  );
}

interface RowProps {
  row: Row;
  info?: CampaignInfo;
  estimate?: number;
  /** Projektet klippet kommer från. */
  runId?: number;
  /** Dold av filtret. Raden finns kvar, så att osparade siffror inte försvinner. */
  hidden: boolean;
  /** Raden som en punkt i Att göra pekade på. */
  highlight: boolean;
  /** Fler mått är öppen. */
  moreOpen: boolean;
  now: number;
  onUpdate: (clip: CampaignClip) => void;
  onToggleMore: () => void;
}

/** Ett inlägg, eller ett klipp utan inlägg. På smal skärm ett kort, på bred skärm en rad med fyra kolumner. */
function ClipRow({ row, info, estimate, runId, hidden, highlight, moreOpen, now, onUpdate, onToggleMore }: RowProps) {
  const saved = row.post ?? row.clip;
  const status = rowStatus(row);
  const [draft, setDraft] = useState<Draft>(() => draftFrom(saved));
  const { busy, error, setError, send, remove } = useRowSave(row, onUpdate);
  const dirty = changed(draft, saved).length > 0;
  const step = stepFor(row, now);

  /** Spara fälten, och statusen om ett steg ges. Det som är skrivet men inte sparat följer med. */
  function save(next?: CampaignStatus) {
    const result = buildPatch(draft, saved, next);
    if ("error" in result) setError(result.error);
    else send(result.body);
  }

  const fields: FieldProps = {
    row,
    draft,
    setDraft,
    busy,
    step,
    label: `${row.clip.id}${row.post ? ` on ${PLATFORM_LABEL[row.post.platform]}` : ""}`,
    onEnter: (e) => {
      if (e.key === "Enter" && dirty) save();
    },
  };

  return (
    <li
      id={rowId(row)}
      hidden={hidden}
      data-row-status={status}
      className={cn(
        "scroll-mt-24 rounded-xl border border-line bg-panel p-4 transition-shadow lg:grid lg:grid-cols-[minmax(0,1fr)_21rem_7.5rem_10.5rem] lg:items-start lg:gap-5",
        highlight && "ring-2 ring-brand"
      )}
    >
      <RowTitle row={row} runId={runId} streamer={info?.streamer} error={error} />
      {POSTED.includes(status) ? (
        <>
          <StatFields {...fields}>
            <MoreButton row={row} open={moreOpen} onToggle={onToggleMore} />
          </StatFields>
          <MoneyFields {...fields} estimate={estimate} />
        </>
      ) : (
        <NotPosted status={status} />
      )}
      {row.post && <MoreMetrics {...fields} open={moreOpen} />}
      <RowActions
        row={row}
        step={step}
        dirty={dirty}
        busy={busy}
        belowMin={(parseCount(draft.views) ?? 0) < minViewsOf(row.clip)}
        info={info}
        onSave={save}
        onRemove={remove}
      />
    </li>
  );
}

/** Raden som en punkt i Att göra pekar på: rulla dit, sätt markören på steget och markera raden en stund. */
function useHighlight() {
  const [highlight, setHighlight] = useState<{ id: string } | null>(null);
  useEffect(() => {
    if (!highlight) return;
    const el = document.getElementById(highlight.id);
    el?.scrollIntoView({ behavior: "smooth", block: "center" });
    el?.querySelector<HTMLElement>("[data-goto]")?.focus({ preventScroll: true });
    const timer = window.setTimeout(() => setHighlight(null), 2500);
    return () => window.clearTimeout(timer);
  }, [highlight]);
  return [highlight?.id ?? null, (id: string) => setHighlight({ id })] as const;
}

function filterLabel(filter: Filter): string {
  if (filter === "postade") return "Posted";
  if (filter === "alla") return "All";
  return STATUS_LABEL[filter];
}

/** Statusarna som filter. Postade räknas per inlägg, de andra per klipp: samma rader som listan visar. */
function StatusChips({ rows, filter, onChange }: { rows: Row[]; filter: Filter; onChange: (filter: Filter) => void }) {
  const size = (f: Filter) => rows.filter((r) => matches(f, rowStatus(r))).length;
  // Statusar utan rader visas inte, utom den som är vald.
  const chips: Filter[] = ["postade", "alla", ...STATUS_ORDER.filter((s) => s === filter || size(s) > 0)];
  return (
    <div role="group" aria-label="Show status" className="flex flex-wrap gap-1.5">
      {chips.map((chip) => (
        <button
          key={chip}
          type="button"
          aria-pressed={filter === chip}
          onClick={() => onChange(chip)}
          className={cn(
            "inline-flex items-center gap-1.5 rounded-full border border-line px-3 py-1 text-xs transition-colors hover:bg-muted",
            filter === chip && "border-brand bg-brand/15 text-foreground"
          )}
        >
          {filterLabel(chip)}
          <span className="tabular-nums font-medium">{size(chip)}</span>
        </button>
      ))}
    </div>
  );
}

function EmptyList({ noClips, filtered }: { noClips: boolean; filtered: boolean }) {
  let text: React.ReactNode = filtered ? "No posts match the filter." : "No posted posts yet. Press All to see all clips.";
  if (noClips) {
    text = (
      <>
        No clips yet. Get clips from a stream on{" "}
        <Link href="/create" className={link}>
          Create clips
        </Link>
        , or upload your{" "}
        <Link href="/uploads" className={link}>
          own video
        </Link>
        .
      </>
    );
  }
  return <p className="rounded-xl border border-dashed px-4 py-12 text-center text-sm text-muted-foreground">{text}</p>;
}

function LengthTable({ rows }: { rows: Row[] }) {
  const cell = "py-1.5 text-right tabular-nums";
  return (
    <section aria-labelledby="langd-rubrik" className="rounded-2xl border border-line bg-panel p-4">
      <h2 id="langd-rubrik" className="text-lg font-semibold">
        Length and views
      </h2>
      <p className="text-xs text-muted-foreground">Posted posts by clip length.</p>
      <table className="mt-2 w-full max-w-md text-sm">
        <thead>
          <tr className="text-xs text-muted-foreground">
            <th scope="col" className="py-1.5 text-left font-normal">
              Length
            </th>
            <th scope="col" className="py-1.5 text-right font-normal">
              Posts
            </th>
            <th scope="col" className="py-1.5 text-right font-normal">
              Average views
            </th>
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {lengthGroups(rows).map((group) => (
            <tr key={group.label} data-length={group.label}>
              <th scope="row" className="py-1.5 text-left font-medium">
                {group.label}
              </th>
              <td className={cell}>{count.format(group.posts)}</td>
              <td className={cell}>{group.avgViews == null ? "–" : count.format(Math.round(group.avgViews))}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

/** Statusfiltret står i adressen (?status=), så att en länk eller omladdning visar samma lista. */
function useFilters() {
  const [filter, setFilter] = useState<Filter>(DEFAULT_FILTER);
  const [search, setSearch] = useState("");

  // Läses i webbläsaren efter första ritningen, så att servern och webbläsaren ritar samma sak.
  useEffect(() => {
    setFilter(parseFilter(new URLSearchParams(window.location.search).get("status")));
  }, []);

  function change(next: Filter) {
    setFilter(next);
    const url = new URL(window.location.href);
    if (next === DEFAULT_FILTER) url.searchParams.delete("status");
    else url.searchParams.set("status", next);
    window.history.replaceState(window.history.state, "", url);
  }

  const filtered = filter !== DEFAULT_FILTER || !!search.trim();
  function clear() {
    change(DEFAULT_FILTER);
    setSearch("");
  }
  return { filter, setFilter: change, search, setSearch, filtered, clear };
}

type Filters = ReturnType<typeof useFilters>;

/** Raden passar sökningen och statusfiltret. */
const showsIn = (f: Filters) => (r: Row) => inScope(r, "", f.search) && matches(f.filter, rowStatus(r));

function ListHeader({ shown, total, f }: { shown: number; total: number; f: Filters }) {
  return (
    <div className="flex flex-wrap items-end justify-between gap-3">
      <h2 id="inlagg-rubrik" className="text-lg font-semibold">
        Posts and clips{" "}
        <span className="font-normal text-muted-foreground">
          (showing {shown} of {total})
        </span>
      </h2>
      <div className="flex flex-wrap gap-2">
        <Input
          aria-label="Search by title or VOD"
          type="search"
          placeholder="Search title or VOD"
          value={f.search}
          onChange={(e) => f.setSearch(e.target.value)}
          className="w-48"
        />
        {f.filtered && (
          <Button variant="ghost" onClick={f.clear}>
            Clear filters
          </Button>
        )}
      </div>
    </div>
  );
}

interface Props {
  clips: CampaignClip[];
  info?: CampaignInfo;
  /** Uppskattad intäkt per klipp (summary.earnings.per_clip). */
  estimates: Map<number, number>;
  runIdFor: (clip: CampaignClip) => number | undefined;
  now: number;
  onUpdate: (clip: CampaignClip) => void;
}

/** Alla rader i kampanjen. Dolda rader finns kvar, så att osparade siffror inte försvinner när filtret byts. */
export function PostedList({ clips, info, estimates, runIdFor, now, onUpdate }: Props) {
  const f = useFilters();
  const more = useMoreOpen();
  const [highlight, setHighlight] = useHighlight();
  const rows = sortRows(rowsOf(clips), now);
  const shows = showsIn(f);
  const shown = rows.filter(shows).length;

  // En länk från Att göra på Overview (#inlagg-12) markerar raden, också när filtret döljer den.
  const hash = typeof window === "undefined" ? "" : window.location.hash.slice(1);
  const target = rows.find((r) => rowId(r) === hash);
  useEffect(() => {
    if (!target) return;
    if (!showsIn(f)(target)) f.clear();
    if (stepFor(target, now) === "analytics_inskickad") more.show(rowId(target));
    setHighlight(rowId(target));
    // Bara en gång, när raden har kommit.
  }, [!!target]);

  return (
    <>
      <section className="mt-4 space-y-4" aria-labelledby="inlagg-rubrik">
        <ListHeader shown={shown} total={rows.length} f={f} />
        <StatusChips rows={rows.filter((r) => inScope(r, "", f.search))} filter={f.filter} onChange={f.setFilter} />
        {shown === 0 && <EmptyList noClips={clips.length === 0} filtered={f.filtered} />}
        <ul className="space-y-3" aria-label="Posts and clips">
          {rows.map((row) => (
            <ClipRow
              key={`${rowId(row)}-${(row.post ?? row.clip).updated}`}
              row={row}
              info={info}
              estimate={estimates.get(row.clip.id)}
              runId={runIdFor(row.clip)}
              hidden={!shows(row)}
              highlight={highlight === rowId(row)}
              moreOpen={!!more.open[rowId(row)]}
              now={now}
              onUpdate={onUpdate}
              onToggleMore={() => more.toggle(rowId(row))}
            />
          ))}
        </ul>
      </section>
      <div className="mt-8">
        <LengthTable rows={rows} />
      </div>
    </>
  );
}
