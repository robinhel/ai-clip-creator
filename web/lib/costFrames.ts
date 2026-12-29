import type { CampaignSession } from "./types";

export type WaitingFrame = CampaignSession & { wanted: number };

/** Öppna sessioner som väntar på att Robin godkänner en kostnadsram. */
export const waitingFrames = (sessions: CampaignSession[]): WaitingFrame[] =>
  sessions.flatMap((s) => (s.closed_at === null && s.budget_wanted_usd != null ? [{ ...s, wanted: s.budget_wanted_usd }] : []));
