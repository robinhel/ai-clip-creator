import { DEMO, demoFetch } from "./demo";

// Startsidan "Idag", kanalpaketen och dagens plan (nya fas 3). Egen liten fetch mot proxyn, som overviewApi.ts:
// api.ts och types.ts rörs inte i den här fasen.

export type PackPlatform = "youtube" | "tiktok" | "instagram";

/** Ett konto i ett kanalpaket, med dagen det är redo efter uppvärmningen. */
export interface PackAccount {
  platform: PackPlatform;
  account: string;
  label: string;
  /** "YYYY-MM-DD" */
  start: string;
  ready_on: string;
  ready: boolean;
}

export interface ChannelPack {
  id: number;
  profile: string;
  name: string;
  /** "HH:MM", svensk tid. */
  post_time: string;
  youtube: string;
  tiktok: string | null;
  instagram: string | null;
  youtube_start: string | null;
  tiktok_start: string | null;
  instagram_start: string | null;
  accounts: PackAccount[];
}

/** POST /campaign/packs. PATCH tar samma fält, alla valfria. */
export interface ChannelPackBody {
  profile: string;
  name: string;
  youtube: string;
  tiktok?: string | null;
  instagram?: string | null;
  post_time?: string;
  youtube_start?: string | null;
  tiktok_start?: string | null;
  instagram_start?: string | null;
}

export interface PlanPost {
  platform: PackPlatform;
  account: string;
  label: string;
  /** ISO-tid med tidszon. */
  at: string;
  /** null för ett förslag. */
  status: string | null;
  post_id: number | null;
  /** true: schemat påminner bara Robin, och appen postar inte själv. */
  reminder: boolean;
}

export interface PlanSlot {
  pack_id: number;
  pack_name: string;
  state: "proposed" | "scheduled" | "no_clip" | "full";
  clip_id: number | null;
  title: string | null;
  score: number | null;
  /** Varför platsen väntar, till exempel uppvärmning eller "Too late today.". null annars. */
  reason: string | null;
  posts: PlanPost[];
}

export interface PlanResponse {
  date: string;
  slots: PlanSlot[];
}

/** Svaret från POST /campaign/plan/schedule. */
export interface ScheduleResult {
  scheduled: { clip_id: number; pack_id: number; platform: PackPlatform; account: string; at: string; post_id: number }[];
  skipped: { clip_id: number | null; reason: string }[];
}

/** Paret paket och klipp i förslaget som visades. Servern svarar 409 om planen har ändrats. */
export interface ExpectedPair {
  pack_id: number;
  clip_id: number;
}

export interface TodayResponse {
  date: string;
  goal: { planned: number; posted: number };
  plan: PlanSlot[];
  /** Klipp som väntar på ja. */
  to_review: number;
  to_submit: { post_id: number; clip_id: number; platform: string; url: string; deadline: string | null }[];
  warming: { platform: PackPlatform; account: string; label: string; pack_name: string; ready_on: string }[];
  winners: { clip_id: number; title: string; views: number; url: string }[];
}

/** Fetch mot proxyn med serverns feltext. Används också av guideApi.ts. */
export async function proxyFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  if (DEMO) return demoFetch<T>(path, init);
  const res = await fetch(`/api${path}`, { ...init, headers: { "Content-Type": "application/json" } });
  if (res.status === 204) return undefined as T;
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

const q = encodeURIComponent;
const send = (method: string, body?: unknown): RequestInit => ({ method, body: body === undefined ? undefined : JSON.stringify(body) });

export const todayApi = {
  today: (profile: string) => proxyFetch<TodayResponse>(`/campaign/today?profile=${q(profile)}`),
  packs: (profile: string) => proxyFetch<{ packs: ChannelPack[] }>(`/campaign/packs?profile=${q(profile)}`),
  addPack: (body: ChannelPackBody) => proxyFetch<ChannelPack>("/campaign/packs", send("POST", body)),
  changePack: (id: number, body: Partial<ChannelPackBody>) => proxyFetch<ChannelPack>(`/campaign/packs/${id}`, send("PATCH", body)),
  deletePack: (id: number) => proxyFetch<void>(`/campaign/packs/${id}`, send("DELETE")),
  plan: (profile: string, date?: string) =>
    proxyFetch<PlanResponse>(`/campaign/plan?profile=${q(profile)}${date ? `&date=${q(date)}` : ""}`),
  /** Utan clip_ids: dagens förslag. Med clip_ids: lediga platser högst 14 dagar fram. Postar inget själv. */
  schedule: (profile: string, body: { date?: string; clip_ids?: number[]; expected?: ExpectedPair[] } = {}) =>
    proxyFetch<ScheduleResult>("/campaign/plan/schedule", send("POST", { profile, ...body })),
};
