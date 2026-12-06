import { DEMO, demoFetch } from "./demo";
import type { ScheduleAnswer } from "./bulk";
import type { CampaignProfileCreate, Genre } from "./types";

// Guiden för nya kampanjer och schemaläggningen av valda klipp. Egen liten fetch mot proxyn, som overviewApi.ts:
// api.ts och types.ts ägs av andra.

/** GET /campaign/profiles/draft?url=. draft: fälten i formuläret som servern hittade. */
export interface CampaignDraft {
  draft: Partial<CampaignProfileCreate>;
  genre: Genre | null;
  /** Vad som hittades och vad Robin ska fylla i själv, på engelska. */
  notes: string[];
}

async function guideFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  if (DEMO) return demoFetch<T>(path, init);
  const res = await fetch(`/api${path}`, { ...init, headers: { "Content-Type": "application/json" } });
  if (res.ok) return res.json() as Promise<T>;
  let detail: unknown;
  try {
    detail = JSON.parse(await res.text()).detail;
  } catch {
    detail = undefined;
  }
  if (res.status === 503 && detail === "Backend unavailable") {
    throw new Error("The app server is not running. Start it and press Try again.");
  }
  if (typeof detail === "string") throw new Error(detail);
  throw new Error(`The server answered with error ${res.status}. Try again.`);
}

export const guideApi = {
  draft: (url: string) => guideFetch<CampaignDraft>(`/campaign/profiles/draft?url=${encodeURIComponent(url)}`),
  /** Valda klipp i paketens lediga platser, högst 14 dagar fram. Postar inget själv. */
  schedule: (profile: string, clipIds: number[]) =>
    guideFetch<ScheduleAnswer>("/campaign/plan/schedule", { method: "POST", body: JSON.stringify({ profile, clip_ids: clipIds }) }),
};
