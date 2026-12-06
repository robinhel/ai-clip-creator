import type { CampaignSummary, ProfileChange } from "./types";

/** Appens tre senaste ändringar, nyast först. */
export function latestChanges(changes: ProfileChange[]): ProfileChange[] {
  return [...changes].sort((a, b) => b.at.localeCompare(a.at)).slice(0, 3);
}

// Kostnaden per syfte i budgeten. Okända syften visas som de heter.
const PURPOSE_LABEL: Record<string, string> = {
  valja: "Picking clips",
  "valja+bilder": "Picking clips (with frames)",
  granska: "Reviewing clips",
  kalibrera: "Comparing the grades",
  variant: "Text for another account",
  chatt: "Chat",
  chattsökning: "Chat search",
  transkribering: "Transcription",
  smak: "Taste analysis",
  efterlikna: "Recreating viral clips",
  förebild: "Why a model clip works",
  repliker: "Finding funny lines",
  variant_cut: "Cut for another version",
  version_hook: "Hook for another version",
  viralpoang: "Viral score",
  "viral-analys": "Why a viral clip works",
  "hook-stil": "Hook font style",
  apify: "Apify, other",
  "apify general": "Finding viral clips (Apify)",
  "apify views": "Fetching views (Apify)",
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
