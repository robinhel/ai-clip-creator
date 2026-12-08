import { errorText } from "./cleanupApi";
import type { Way, When } from "./publishPrefs";
import type { Platform, SchedulePlatform } from "./types";

/** Plattformarna i den ordning de visas och skickas. TikTok först: ett utkast kopierar captionen i klicket. */
export const ORDER: Platform[] = ["tiktok", "youtube_shorts", "instagram_reels"];

/** Plattformen i schemat. Alla tre kan schemaläggas (campaign/schedule.py). */
export const SCHEDULE: Record<Platform, SchedulePlatform> = { tiktok: "tiktok", youtube_shorts: "youtube", instagram_reels: "instagram" };

const SHORT: Record<Platform, string> = { tiktok: "TikTok", youtube_shorts: "YouTube", instagram_reels: "Instagram" };
export const shortName = (p: Platform) => SHORT[p];

/** De ikryssade. Robins egna val gäller; innan dess preset, sedan de sparade, annars den första öppna.
 * busy: plattformar som inte kan skickas nu (schemalagd, uppladdning som väntar). De sparade och reserven hoppar över dem. */
export function pickPlatforms(
  open: Platform[],
  chosen: Platform[] | null,
  preset: Platform | undefined,
  saved: Platform[] | undefined,
  busy: Platform[] = []
): Platform[] {
  if (chosen) return chosen.filter((p) => open.includes(p));
  const free = open.filter((p) => !busy.includes(p));
  const start = preset ? [preset].filter((p) => open.includes(p)) : (saved ?? []).filter((p) => free.includes(p));
  if (start.length) return ORDER.filter((p) => start.includes(p));
  // Går ingen att skicka blir den första öppna kvar, så att dess del visar varför.
  return (free.length ? free : open).slice(0, 1);
}

export const toggle = (list: Platform[], p: Platform, on: boolean): Platform[] =>
  ORDER.filter((x) => (x === p ? on : list.includes(x)));

/** Senare: en uppladdning vid tiden, eller en påminnelse om att posta själv på TikTok. */
export const canLater = (p: Platform, way: Way | undefined) => way === "direkt" || (way === "sjalv" && p === "tiktok");

/** Det som huvudknappen skickar. Med flera ikryssade har posta själv Nu en egen knapp i sin del (beslut 12). */
export function sendable(selected: Platform[], ways: Partial<Record<Platform, Way>>, when: When): Platform[] {
  if (selected.length <= 1) return selected;
  return selected.filter((p) => !(ways[p] === "sjalv" && when === "nu"));
}

/** Knappens text med flera plattformar, till exempel "Post to TikTok + YouTube". */
export const manyText = (platforms: Platform[], when: When) =>
  platforms.length ? `${when === "senare" ? "Schedule on" : "Post to"} ${platforms.map(shortName).join(" + ")}` : "Post yourself above";

/** Varför huvudknappen är låst, eller null när alla valda delar är gröna. */
export function lockReason(r: {
  open: number;
  selected: number;
  sendable: number;
  /** Gemensamt för alla, som tiden för Senare. */
  common: string | null;
  parts: { platform: Platform; reason: string | null }[];
}): string | null {
  if (!r.open) return "The clip is already on all the campaign's platforms.";
  if (!r.selected) return "Choose at least one platform.";
  if (!r.sendable) return "Post yourself on each platform with its own button above.";
  if (r.common) return r.common;
  const part = r.parts.find((x) => x.reason);
  if (!part) return null;
  return r.selected > 1 ? `${shortName(part.platform)}: ${part.reason}` : part.reason;
}

export type Result<T> = { ok: true; value: T } | { ok: false; error: string };

/** Uppladdningen pågår, så ett nytt försök kan ge dubbelpost. YouTube: uploading och uploaded (behandlas).
 * TikTok direkt: processing och TikToks egna processing_*. Instagram: uploading och processing.
 * Avslutade (processed, published, failed) spärrar inte, även om inlägget aldrig länkas, som en privat YouTube-video. */
export const uploadRunning = (status: string | undefined) =>
  status === "uploading" || status === "uploaded" || !!status?.startsWith("processing");

/** Det som ska skickas, utan plattformar som redan lyckades. Try again får aldrig posta dem en gång till. */
export const notDone = <T>(results: Partial<Record<Platform, Result<T>>> | null, list: Platform[]) =>
  list.filter((p) => !results?.[p]?.ok);

/** Ett anrop per plattform, ett i taget. Ett fel stoppar inte de andra.
 * En i taget: varje plattform har eget lås, men samtidiga skrivningar i samma databas är inte provade. */
export async function runEach<T>(platforms: Platform[], call: (p: Platform) => Promise<T>): Promise<Partial<Record<Platform, Result<T>>>> {
  const results: Partial<Record<Platform, Result<T>>> = {};
  for (const p of platforms) {
    try {
      results[p] = { ok: true, value: await call(p) };
    } catch (err) {
      results[p] = { ok: false, error: errorText(err, "That did not work. Try again.") };
    }
  }
  return results;
}
