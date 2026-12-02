import type { CampaignLearning, CampaignSummary, ProfileChange } from "./types";

type View = CampaignLearning["views"][number];

/** De tre klippen med flest visningar. Ett klipp med flera inlägg visas en gång, med sitt bästa inlägg. */
export function topClips(views: View[]): View[] {
  const best = new Map<number, View>();
  for (const v of views) {
    if (v.views === null) continue;
    const seen = best.get(v.clip_id);
    if (!seen || v.views > (seen.views ?? 0)) best.set(v.clip_id, v);
  }
  return [...best.values()].sort((a, b) => (b.views ?? 0) - (a.views ?? 0)).slice(0, 3);
}

/** Appens tre senaste ändringar, nyast först. */
export function latestChanges(changes: ProfileChange[]): ProfileChange[] {
  return [...changes].sort((a, b) => b.at.localeCompare(a.at)).slice(0, 3);
}

/** Ett värde i profilen som text: listor med komma, tomt som none. */
export function showValue(value: unknown): string {
  if (value === null || value === undefined) return "none";
  if (Array.isArray(value)) return value.join(", ");
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

/** Andelen ja den här veckan och skillnaden mot förra veckan, i hela procent. null utan svar den här veckan. */
export function weekYes(weeks: CampaignLearning["yes_rate_weeks"]): { pct: number; diff: number | null } | null {
  const now = weeks.at(-1)?.yes_pct ?? null;
  if (now === null) return null;
  const before = weeks.at(-2)?.yes_pct ?? null;
  const pct = Math.round(now); // servern svarar med decimaler
  return { pct, diff: before === null ? null : pct - Math.round(before) };
}

// Kostnaden per syfte i budgeten. Okända syften visas som de heter.
const PURPOSE_LABEL: Record<string, string> = {
  valja: "Picking clips",
  granska: "Reviewing clips",
  kalibrera: "Comparing the grades",
  variant: "Text for another account",
  chatt: "Chat",
  chattsökning: "Chat search",
  transkribering: "Transcription",
  smak: "Taste analysis",
};

export interface CostRow {
  purpose: string;
  label: string;
  calls: number;
  usd: number;
  /** Andel av månadens kostnad i procent, avrundad. */
  share: number;
}

/** Syftena med dyrast först, och summan av anrop och kostnad. */
export function costRows(byPurpose: CampaignSummary["budget"]["by_purpose"]): { rows: CostRow[]; calls: number; usd: number } {
  const list = Object.entries(byPurpose);
  const usd = list.reduce((s, [, p]) => s + p.usd, 0);
  const calls = list.reduce((s, [, p]) => s + p.calls, 0);
  const rows = list
    .map(([purpose, p]) => ({
      purpose,
      label: PURPOSE_LABEL[purpose] ?? purpose,
      calls: p.calls,
      usd: p.usd,
      share: usd > 0 ? Math.round((p.usd / usd) * 100) : 0,
    }))
    .sort((a, b) => b.usd - a.usd);
  return { rows, calls, usd };
}
