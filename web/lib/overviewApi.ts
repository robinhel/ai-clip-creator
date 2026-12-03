import { DEMO, demoFetch } from "./demo";
import type { CampaignSummary } from "./types";

// Overview för en kampanj (GET /campaign/summary?profile=). Egen liten fetch mot proxyn, som liveApi.ts:
// api.ts och types.ts är spärrade tills etapp 4 av lärandet är i dev.

/** Samma form som CampaignSummary, men bara för kampanjen, plus visningar per vecka. */
export type CampaignOverviewSummary = CampaignSummary & {
  /** De senaste 8 veckorna. week: ISO-datum för måndagen. Saknas hos äldre servrar. */
  views_by_week?: { week: string; views: number }[];
};

async function overviewFetch<T>(path: string): Promise<T> {
  if (DEMO) return demoFetch<T>(path);
  const res = await fetch(`/api${path}`, { headers: { "Content-Type": "application/json" } });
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

export const overviewApi = {
  /** Utan profile: hela appen. */
  summary: (profile?: string | null) =>
    overviewFetch<CampaignOverviewSummary>(profile ? `/campaign/summary?profile=${encodeURIComponent(profile)}` : "/campaign/summary"),
};
