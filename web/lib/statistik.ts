import type { CampaignClip, CampaignStatus, ClipPost, PostStatus } from "./types";
import { parseNumber } from "./numbers";
import { hasCampaign } from "./campaignName";
import { serverTime } from "./utils";

/** Siffrorna som fylls i per inlägg, med orden som Statistik visar. */
export const STATS = [
  { key: "views", label: "Views" },
  { key: "likes", label: "Likes" },
  { key: "comments", label: "Comments" },
  { key: "shares", label: "Shares" },
] as const;
export type StatKey = (typeof STATS)[number]["key"];

const PERCENT = { max: 100, hint: "enter a number from 0 to 100, for example 45.5." } as const;

/** Fler mått per inlägg, ifyllda från TikTok Studio. Sparningar är ett helt tal, de andra tal med decimaler upp till max. */
export const METRICS = [
  { key: "avg_watch_s", label: "Watch time (s)", max: Infinity, hint: "enter the seconds, for example 6.4." },
  { key: "full_pct", label: "Watched full (%)", ...PERCENT },
  { key: "fyp_pct", label: "From For You (%)", ...PERCENT },
  { key: "saves", label: "Saves", hint: "enter a whole number without decimals, for example 12." },
  { key: "countries_pct", label: "From the campaign's countries (%)", ...PERCENT },
] as const;
export type MetricKey = (typeof METRICS)[number]["key"];
type Metric = (typeof METRICS)[number];
type Field = StatKey | "paid" | MetricKey;

/** Det som står i radens fält, som text. paid är fältet Betalt i dollar. */
export type Draft = Record<Field, string>;

/** Det som är sparat. paid_usd och måtten saknas på en rad utan inlägg: den har inga fält för dem. */
export type Saved = Pick<ClipPost, StatKey> & { paid_usd?: number | null } & Partial<Record<MetricKey, number | null>>;

export type PatchBody = Partial<Record<StatKey | "paid_usd" | MetricKey, number | null>> & { status?: CampaignStatus };

export function draftFrom(saved: Saved): Draft {
  const metrics = Object.fromEntries(METRICS.map(({ key }) => [key, saved[key]?.toString() ?? ""]));
  return {
    ...(metrics as Record<MetricKey, string>),
    views: saved.views?.toString() ?? "",
    likes: saved.likes?.toString() ?? "",
    comments: saved.comments?.toString() ?? "",
    shares: saved.shares?.toString() ?? "",
    paid: saved.paid_usd == null ? "" : saved.paid_usd.toFixed(2),
  };
}

/** Fälten som skiljer sig från det sparade. Betalt och måtten finns bara på en rad med inlägg. */
export function changed(draft: Draft, saved: Saved): Field[] {
  const before = draftFrom(saved);
  const postOnly: Field[] = ["paid", ...METRICS.map((m) => m.key)];
  const keys: Field[] = [...STATS.map((s) => s.key), ...(saved.paid_usd !== undefined ? postOnly : [])];
  return keys.filter((key) => draft[key].trim() !== before[key]);
}

/** Ett tal i engelskt format (2,500 eller 1,000.50) med högst så många decimaler. undefined: texten går inte att läsa. */
function parseDecimals(text: string, decimals: number): number | null | undefined {
  const value = parseNumber(text);
  if (value === null) return null;
  const fraction = text.replace(/\s/g, "").split(".")[1] ?? "";
  return Number.isNaN(value) || fraction.length > decimals ? undefined : value;
}

/** Antalet i ett fält, som 2,500. undefined: texten är inget helt tal. */
export const parseCount = (text: string) => parseDecimals(text, 0);

/** Beloppet i fältet Betalt, som 12.50. undefined: texten är inget belopp. */
export const parseUsd = (text: string) => parseDecimals(text, 2);

/** Talet i ett mått. Sparningar är ett helt tal, de andra tal med decimaler, högst max. undefined: texten går inte att läsa. */
function parseMetric(metric: Metric, draft: Draft): number | null | undefined {
  if (metric.key === "saves") return parseCount(draft.saves);
  const value = parseDecimals(draft[metric.key], Infinity);
  return value != null && value > metric.max ? undefined : value;
}

/**
 * Det som ska sparas: de ändrade fälten och, om ett steg ges, den nya statusen i samma anrop.
 * Så försvinner inget som är skrivet men inte sparat när Robin trycker Betald eller ett annat steg.
 */
export function buildPatch(draft: Draft, saved: Saved, status?: CampaignStatus): { body: PatchBody } | { error: string } {
  const body: PatchBody = {};
  for (const key of changed(draft, saved)) {
    const metric = METRICS.find((m) => m.key === key);
    if (metric) {
      const value = parseMetric(metric, draft);
      if (value === undefined) return { error: `${metric.label}: ${metric.hint}` };
      body[metric.key] = value;
      continue;
    }
    const value = key === "paid" ? parseUsd(draft.paid) : parseCount(draft[key]);
    if (value === undefined) return { error: errorFor(key) };
    body[key === "paid" ? "paid_usd" : key] = value;
  }
  if (status) body.status = status;
  return { body };
}

/** Felet när Betalt eller ett av de fyra talen inte går att läsa. */
function errorFor(key: Field): string {
  if (key === "paid") return "Paid: enter the amount in dollars, for example 12.50.";
  return `${STATS.find((s) => s.key === key)!.label}: enter a whole number without decimals, for example 2500.`;
}

/** Tittartiden i procent av klippets längd, med en decimal. null: längden eller tittartiden saknas. */
export function watchPctOfLength(avgWatchS?: number | null, lengthS?: number | null): number | null {
  if (avgWatchS == null || !lengthS) return null;
  return Math.round((avgWatchS / lengthS) * 1000) / 10;
}

/** En rad i tabellen Längd och visningar. avgViews: snittet för inlägg med visningar, null när inget har några. */
export interface LengthGroup {
  label: string;
  posts: number;
  avgViews: number | null;
}

const LENGTHS: { label: string; has: (seconds: number) => boolean }[] = [
  { label: "Under 15 s", has: (s) => s < 15 },
  { label: "15–20 s", has: (s) => s >= 15 && s <= 20 },
  { label: "Over 20 s", has: (s) => s > 20 },
];

function lengthGroup(label: string, rows: Row[]): LengthGroup {
  const views = rows.map((r) => r.post?.views).filter((v): v is number => v != null);
  const avgViews = views.length ? views.reduce((sum, v) => sum + v, 0) / views.length : null;
  return { label, posts: rows.length, avgViews };
}

/** Inlägg och snittvisningar per klippets längd. Räknas per inlägg. Okänd längd bara när den har inlägg. */
export function lengthGroups(rows: Row[]): LengthGroup[] {
  const posts = rows.filter((r) => r.post);
  const groups = LENGTHS.map(({ label, has }) =>
    lengthGroup(label, posts.filter(({ clip }) => clip.length_s != null && has(clip.length_s)))
  );
  const unknown = posts.filter(({ clip }) => clip.length_s == null);
  return unknown.length ? [...groups, lengthGroup("Unknown length", unknown)] : groups;
}

/** Statusar där klippet har minst ett inlägg. */
export const POSTED: CampaignStatus[] = ["postad", "inskickad", "analytics_inskickad", "betald"];
const STATUSES: CampaignStatus[] = ["renderad", "underkand", "godkand", "nekad", "postad_utan_lank", ...POSTED];

/** Filtret i Statistik: postade inlägg (standard), alla eller en status. Står i adressen som ?status=. */
export type Filter = CampaignStatus | "postade" | "alla";
export const DEFAULT_FILTER: Filter = "postade";

/** ?status= ur adressen. Okänt eller tomt ger standard, så att en gammal länk ändå visar något. */
export function parseFilter(text?: string | null): Filter {
  return text === "alla" || STATUSES.includes(text as CampaignStatus) ? (text as Filter) : DEFAULT_FILTER;
}

export const matches = (filter: Filter, status: CampaignStatus) =>
  filter === "alla" || (filter === "postade" ? POSTED.includes(status) : filter === status);

/** Raden hör till vald kampanj och passar sökningen på titel eller VOD. */
export function inScope({ clip }: Row, campaign: string, search: string): boolean {
  if (campaign && clip.profile !== campaign) return false;
  const needle = search.trim().toLowerCase();
  return !needle || clip.title.toLowerCase().includes(needle) || clip.vod_id.includes(needle);
}

// Ett steg bakåt, så att ett felklick går att ångra. Samma steg som servern tillåter (NEXT_STATUS i campaign/api.py).
const BACK: Partial<Record<CampaignStatus, CampaignStatus>> = {
  postad: "godkand",
  postad_utan_lank: "godkand",
  inskickad: "postad",
  analytics_inskickad: "inskickad",
  betald: "inskickad",
};
const BEFORE_PAID: PostStatus[] = ["inskickad", "analytics_inskickad"];

/** Statusen som Ångra går tillbaka till. Betald går tillbaka till statusen före Betald. null: inget Ångra. */
export function undoStatus({ clip, post }: Row): CampaignStatus | null {
  const prev = post?.status === "betald" ? post.prev_status : null;
  if (prev && BEFORE_PAID.includes(prev)) return prev;
  return BACK[post?.status ?? clip.status] ?? null;
}

/** Efter så många dagar utan ändring påminner Att göra om visningarna igen. */
export const REFRESH_DAYS = 3;
const DAY_MS = 86_400_000;

/** Steget som väntar på Robin. posta görs i Att posta, de andra på raden i Statistik. */
export type Step = "inskickad" | "analytics_inskickad" | "visningar" | "betald" | "visningar_igen" | "posta";
const STEP_ORDER: Step[] = ["inskickad", "analytics_inskickad", "visningar", "betald", "visningar_igen", "posta"];

/** En rad i Statistik: ett inlägg, eller ett klipp utan inlägg. */
export interface Row {
  clip: CampaignClip;
  post?: ClipPost;
}

export interface TodoItem extends Row {
  key: string;
  step: Step;
  /** id på raden i Statistik, eller null när steget görs i Att posta. */
  rowId: string | null;
  /** Kampanjens minsta visningar för betalning. */
  minViews: number;
}

export const rowId = ({ clip, post }: Row) => (post ? `inlagg-${post.id}` : `klipp-${clip.id}`);

/** Kampanjens gräns. Servern använder 2000 när kampanjen inte går att läsa. */
export const minViewsOf = (clip: CampaignClip) => clip.min_views ?? 2000;

/** Statusen på raden: inläggets, eller klippets när det inte har några inlägg. */
export const rowStatus = ({ clip, post }: Row): CampaignStatus => post?.status ?? clip.status;

/** Raderna i Statistik: en per inlägg, och en för ett klipp utan inlägg. */
export function rowsOf(clips: CampaignClip[]): Row[] {
  return clips.flatMap((clip) => (clip.posts?.length ? clip.posts.map((post) => ({ clip, post })) : [{ clip }]));
}

/** Visningarna, när inget annat väntar: först fylls de i, sedan påminner Att göra efter REFRESH_DAYS. */
function viewsStep(data: CampaignClip | ClipPost, now: number): Step | null {
  if (data.views == null) return "visningar";
  return now - serverTime(data.updated) >= REFRESH_DAYS * DAY_MS ? "visningar_igen" : null;
}

/** Steget som väntar på raden, eller null. */
export function stepFor(row: Row, now: number): Step | null {
  const data = row.post ?? row.clip;
  switch (rowStatus(row)) {
    case "godkand":
      return "posta";
    case "postad":
      // General har ingen Content Rewards att skicka in till: bara visningarna.
      return hasCampaign(row.clip.profile) ? "inskickad" : viewsStep(data, now);
    case "inskickad":
      if (data.views != null && data.views >= minViewsOf(row.clip)) return "analytics_inskickad";
      return viewsStep(data, now);
    case "analytics_inskickad":
      return "betald";
    default:
      return null;
  }
}

/** Stegen som gäller en avstängd kampanj: bara visningarna. Skicka in och menyn visar den inte. */
const OFF_STEPS: Step[] = ["visningar", "visningar_igen"];

/** Att göra: ett steg per inlägg, det mest brådskande först. */
export function todoItems(clips: CampaignClip[], now: number): TodoItem[] {
  return rowsOf(clips)
    .map((row) => ({ row, step: stepFor(row, now) }))
    .filter((x): x is { row: Row; step: Step } => x.step !== null)
    .filter(({ row, step }) => !row.clip.campaign_off || OFF_STEPS.includes(step))
    .sort((a, b) => STEP_ORDER.indexOf(a.step) - STEP_ORDER.indexOf(b.step))
    .map(({ row, step }) => ({
      ...row,
      key: rowId(row),
      step,
      rowId: step === "posta" ? null : rowId(row),
      minViews: minViewsOf(row.clip),
    }));
}

// Postade rader utan steg kommer efter dem med steg, i statusens ordning. Opostade klipp sist.
const DONE_ORDER: CampaignStatus[] = ["inskickad", "analytics_inskickad", "postad", "betald"];

function rank(row: Row, now: number): number {
  const step = stepFor(row, now);
  if (step && step !== "posta") return STEP_ORDER.indexOf(step);
  const done = DONE_ORDER.indexOf(rowStatus(row));
  return done >= 0 ? 10 + done : 20;
}

/** Det som behöver göras först. Inom samma steg: det som har väntat längst först. */
export function sortRows<T extends Row>(rows: T[], now: number): T[] {
  const time = (r: Row) => serverTime((r.post ?? r.clip).created);
  return [...rows].sort((a, b) => rank(a, now) - rank(b, now) || time(a) - time(b));
}
