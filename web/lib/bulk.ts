import type { ScheduleResult } from "./todayApi";
import type { CampaignClip, Platform } from "./types";

// Massåtgärder i kön: urvalet, anropen ett i taget och sammanräkningen per klipp.

/** Resultatet för ett klipp. error: serverns text när anropet misslyckades. */
export interface BulkResult {
  id: number;
  ok: boolean;
  error?: string;
  /** Vad som gjordes, till exempel när klippet postas. */
  note?: string;
}

export const toggle = (selected: number[], id: number) => (selected.includes(id) ? selected.filter((x) => x !== id) : [...selected, id]);

/** Urvalet utan klipp som inte syns längre, till exempel efter att listan lästs om. */
export const visibleSelection = (selected: number[], shown: number[]) => selected.filter((id) => shown.includes(id));

/** Kör call för ett klipp i taget. Ett fel stoppar inte resten. */
export async function oneByOne(ids: number[], call: (id: number) => Promise<unknown>): Promise<BulkResult[]> {
  const results: BulkResult[] = [];
  for (const id of ids) {
    try {
      await call(id);
      results.push({ id, ok: true });
    } catch (err) {
      results.push({ id, ok: false, error: err instanceof Error ? err.message : "Something went wrong." });
    }
  }
  return results;
}

/** Som "3 approved, 1 failed: <skäl>". Samma skäl står en gång. */
export function summary(results: BulkResult[], done: string): string {
  const ok = results.filter((r) => r.ok).length;
  const failed = results.filter((r) => !r.ok);
  if (failed.length === 0) return `${ok} ${done}`;
  const reasons = [...new Set(failed.map((r) => r.error ?? "Unknown error"))];
  return `${ok} ${done}, ${failed.length} failed: ${reasons.join("; ")}`;
}

const when = new Intl.DateTimeFormat("en-GB", { timeZone: "Europe/Stockholm", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });

/** Ett resultat per valt klipp ur schemaläggningens svar, med plattform och tid för det schemalagda och skälen för det hoppade. */
export function scheduleResults(ids: number[], answer: ScheduleResult): BulkResult[] {
  return ids.map((id) => {
    const posts = answer.scheduled.filter((s) => s.clip_id === id);
    const skipped = answer.skipped.filter((s) => s.clip_id === id).map((s) => s.reason);
    if (posts.length) {
      const note = posts.map((p) => `${p.platform} ${when.format(new Date(p.at))}`).join(", ");
      return { id, ok: true, note: skipped.length ? `${note}; skipped: ${skipped.join("; ")}` : note };
    }
    return { id, ok: false, error: skipped[0] ?? "The server did not schedule the clip." };
  });
}

const SCHEDULE_NAMES: [Platform, string][] = [
  ["youtube_shorts", "YouTube"],
  ["tiktok", "TikTok"],
  ["instagram_reels", "Instagram"],
];

/** Frågan innan valda klipp schemaläggs, med kampanjens plattformar. */
export function scheduleQuestion(n: number, platforms: Platform[]): string {
  const names = SCHEDULE_NAMES.filter(([p]) => platforms.includes(p)).map(([, name]) => name);
  const list = names.length > 1 ? `${names.slice(0, -1).join(", ")} and ${names.at(-1)}` : (names[0] ?? "YouTube");
  return `Schedule ${n} clip${n === 1 ? "" : "s"} on ${list}?`;
}

/** Vad Mark as submitted gör för ett klipp: inläggen som väntar, klippet självt (äldre servrar) eller ett skäl att hoppa över. */
export function submitStep(clip: CampaignClip): { posts: number[] } | { clip: true } | { skip: string } {
  if (!clip.posts?.length) return { clip: true };
  const posts = clip.posts.filter((p) => p.status === "postad").map((p) => p.id);
  return posts.length ? { posts } : { skip: "No post waits to be submitted." };
}

/** Länkarna att skicka in, en per rad: inläggen som väntar, annars klippets länk (äldre servrar). */
export function submitLinks(clips: CampaignClip[]): string {
  return clips
    .flatMap((c) => (c.posts?.length ? c.posts.filter((p) => p.status === "postad").map((p) => p.url) : c.url ? [c.url] : []))
    .join("\n");
}
