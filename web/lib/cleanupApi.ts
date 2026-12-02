import { DEMO, demoFetch } from "./demo";

// Arkivera, radera och städa (kontrakt-cleanup.md). Egen liten fetch mot proxyn, som overviewApi.ts:
// api.ts och types.ts är spärrade tills etapp 4 av lärandet är i dev.

export interface FreedBytes {
  freed_bytes: number;
  freed_gb: number;
}

export interface BlockedPost {
  id: number;
  platform: string;
  account: string;
  url: string;
  status: string;
  views: number | null;
}

export interface DeleteCampaignResult extends FreedBytes {
  profile: string;
  clips_deleted: number[];
  clips_kept: number[];
  runs_deleted: number[];
  projects_deleted: number;
  vods_deleted: string[];
  saved: string;
  files_deleted: string[];
}

export interface DeleteRunResult extends FreedBytes {
  run_id: number;
  clips_deleted: number[];
  vod_deleted: boolean;
  files_deleted: string[];
}

export interface DeleteClipResult extends FreedBytes {
  clip_id: number;
  files_deleted: string[];
}

export interface CleanupVod {
  vod_id: string;
  run_ids: number[];
  bytes: number;
  in_use: boolean;
  other_campaigns: string[];
  top_clips: { id: number; title: string; views: number; profile: string }[];
}

export interface CleanupCampaign {
  profile: string;
  campaign: string;
  exists: boolean;
  archived: boolean;
  active: boolean;
  work_bytes: number;
  out_bytes: number;
  vods: CleanupVod[];
}

export interface BackupFile {
  path: string;
  bytes: number;
  modified: string;
}

export interface CleanupOverview {
  campaigns: CleanupCampaign[];
  backups: { file: string; keep: BackupFile[]; remove: BackupFile[] }[];
  backups_remove_bytes: number;
  scheduled_old: number;
  scout_hidden: number;
}

export interface CleanupVodsResult extends FreedBytes {
  profile: string;
  removed: { vod_id: string; bytes: number }[];
  skipped: { vod_id: string; reason: string }[];
  warnings: { vod_id: string; bytes: number; clips: unknown[] }[];
}

export interface CleanupBackupsResult extends FreedBytes {
  removed: string[];
  kept: string[];
  dry_run: boolean;
}

export interface CleanupScheduledResult {
  removed: number;
  ids: number[];
  dry_run: boolean;
}

export interface CleanupScoutResult {
  removed: number;
  refs: string[];
  dry_run: boolean;
}

/** En raderad kampanj och vad den tjänade, i USD (GET /campaign/deleted). */
export interface DeletedCampaign {
  id: string;
  name: string;
  earned: number;
  paid: number;
}

/** Ett fel från servern. 409 har skälen och, för klipp, posterna som stoppar. */
export class CleanupError extends Error {
  constructor(
    message: string,
    public status: number,
    public reasons: string[] = [],
    public posts: BlockedPost[] = []
  ) {
    super(message);
  }
}

/** Felet ur svarets detail: en text (400, 404) eller {message, reasons, posts} (409). */
export function cleanupError(status: number, detail: unknown): CleanupError {
  if (status === 503 && detail === "Backend unavailable") {
    return new CleanupError("The app server is not running. Start it and press Try again.", status);
  }
  if (typeof detail === "string") return new CleanupError(detail, status);
  if (detail && typeof detail === "object" && "message" in detail) {
    const d = detail as { message: unknown; reasons?: unknown; posts?: unknown };
    return new CleanupError(
      String(d.message),
      status,
      Array.isArray(d.reasons) ? d.reasons.map(String) : [],
      Array.isArray(d.posts) ? (d.posts as BlockedPost[]) : []
    );
  }
  return new CleanupError(`The server answered with error ${status}. Try again.`, status);
}

async function cleanupFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  if (DEMO) return demoFetch<T>(path, init);
  const res = await fetch(`/api${path}`, { ...init, headers: { "Content-Type": "application/json" } });
  if (res.ok) return res.json() as Promise<T>;
  let detail: unknown;
  try {
    detail = JSON.parse(await res.text()).detail;
  } catch {
    detail = undefined;
  }
  throw cleanupError(res.status, detail);
}

const post = <T>(path: string, body: object) => cleanupFetch<T>(path, { method: "POST", body: JSON.stringify(body) });

export const cleanupApi = {
  setArchived: (id: string, archived: boolean) =>
    cleanupFetch<unknown>(`/campaign/profiles/${encodeURIComponent(id)}/archived`, {
      method: "PUT",
      body: JSON.stringify({ archived }),
    }),
  deleteCampaign: (id: string) =>
    cleanupFetch<DeleteCampaignResult>(
      `/campaign/profiles/${encodeURIComponent(id)}?confirm=${encodeURIComponent(id)}`,
      { method: "DELETE" }
    ),
  deleteClip: (id: number) => cleanupFetch<DeleteClipResult>(`/campaign/clips/${id}`, { method: "DELETE" }),
  deleteRun: (id: number) => cleanupFetch<DeleteRunResult>(`/campaign/runs/${id}`, { method: "DELETE" }),
  overview: () => cleanupFetch<CleanupOverview>("/campaign/cleanup"),
  deleted: () => cleanupFetch<{ campaigns: DeletedCampaign[] }>("/campaign/deleted").then((r) => r.campaigns),
  vods: (profile: string, force = false) => post<CleanupVodsResult>("/campaign/cleanup/vods", { profile, force }),
  // dry_run skickas alltid: servern förhandsvisar om det saknas.
  backups: (dry_run: boolean) => post<CleanupBackupsResult>("/campaign/cleanup/backups", { dry_run }),
  scheduled: (dry_run: boolean) => post<CleanupScheduledResult>("/campaign/cleanup/scheduled", { dry_run }),
  scout: (dry_run: boolean) => post<CleanupScoutResult>("/campaign/cleanup/scout", { dry_run }),
};

/** Felets text, med skälen efter, för en rad i appen. */
export function errorText(err: unknown, fallback: string): string {
  if (err instanceof CleanupError && err.reasons.length) return `${err.message} ${err.reasons.join(" ")}`;
  return err instanceof Error ? err.message : fallback;
}
