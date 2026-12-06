import { proxyFetch } from "./todayApi";
import type { CampaignProfileCreate, Genre } from "./types";

// Guiden för nya kampanjer. Samma fetch mot proxyn som todayApi.ts.

/** GET /campaign/profiles/draft?url=. draft: bara fälten som servern hittade, inga förval. */
export interface CampaignDraft {
  draft: Partial<CampaignProfileCreate>;
  genre: Genre | null;
  /** Vad som hittades och vad Robin ska fylla i själv, på engelska. */
  notes: string[];
}

/** Bara en länk till Content Rewards blir kampanjens content_rewards_url. */
export function isContentRewardsUrl(url: string): boolean {
  try {
    const host = new URL(url).hostname;
    return host === "contentrewards.com" || host.endsWith(".contentrewards.com");
  } catch {
    return false;
  }
}

export const guideApi = {
  draft: (url: string) => proxyFetch<CampaignDraft>(`/campaign/profiles/draft?url=${encodeURIComponent(url)}`),
};
