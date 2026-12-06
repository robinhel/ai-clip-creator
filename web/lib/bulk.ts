import type { CampaignClip } from "./types";

// Massåtgärder i kön: urvalet, anropen ett i taget och sammanräkningen per klipp.

/** Resultatet för ett klipp. error: serverns text när anropet misslyckades. */
export interface BulkResult {
  id: number;
  ok: boolean;
  error?: string;
  /** Vad som gjordes, till exempel när klippet postas. */
  note?: string;
}

/** Svaret från POST /campaign/plan/schedule. */
export interface ScheduleAnswer {
  scheduled: { clip_id: number; pack_id: number; platform: string; account: string; at: string; post_id: number }[];
  skipped: { clip_id: number; reason: string }[];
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

/** Ett resultat per valt klipp ur schemaläggningens svar, med plattform och tid för det schemalagda. */
export function scheduleResults(ids: number[], answer: ScheduleAnswer): BulkResult[] {
  return ids.map((id) => {
    const posts = answer.scheduled.filter((s) => s.clip_id === id);
    if (posts.length) return { id, ok: true, note: posts.map((p) => `${p.platform} ${when.format(new Date(p.at))}`).join(", ") };
    const skipped = answer.skipped.find((s) => s.clip_id === id);
    return { id, ok: false, error: skipped?.reason ?? "The server did not schedule the clip." };
  });
}

/** Länkarna att skicka in, en per rad: inläggen som väntar, annars klippets länk (äldre servrar). */
export function submitLinks(clips: CampaignClip[]): string {
  return clips
    .flatMap((c) => (c.posts?.length ? c.posts.filter((p) => p.status === "postad").map((p) => p.url) : c.url ? [c.url] : []))
    .join("\n");
}
