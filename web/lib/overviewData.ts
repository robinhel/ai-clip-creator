import type { CampaignLearning, CampaignSummary, ProfileChange } from "./types";

export function topClips(views: CampaignLearning["views"]): CampaignLearning["views"] {
  throw new Error("not built");
}

export function latestChanges(changes: ProfileChange[]): ProfileChange[] {
  throw new Error("not built");
}

export function showValue(value: unknown): string {
  throw new Error("not built");
}

export function weekYes(weeks: CampaignLearning["yes_rate_weeks"]): { pct: number; diff: number | null } | null {
  throw new Error("not built");
}

export interface CostRow {
  purpose: string;
  label: string;
  calls: number;
  usd: number;
  share: number;
}

export function costRows(byPurpose: CampaignSummary["budget"]["by_purpose"]): { rows: CostRow[]; calls: number; usd: number } {
  throw new Error("not built");
}
