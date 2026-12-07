import type { Platform } from "./types";

/** Senaste valen i Publicera: plattformar, sätt per plattform, när och tid. Sparas i localStorage. */
export const PUBLISH_PREFS = "publicera-val";

export type Way = "utkast" | "direkt" | "sjalv";
export type When = "nu" | "senare";

export interface PublishPrefs {
  platforms?: Platform[];
  ways?: Partial<Record<Platform, Way>>;
  when?: When;
  /** Tiden i fältet, som "2026-11-28T18:00" i Stockholmstid. */
  local?: string;
}

const PLATFORMS: Platform[] = ["tiktok", "youtube_shorts", "instagram_reels"];
const WAYS: Way[] = ["utkast", "direkt", "sjalv"];

/** Läser sparade val. Okända värden hoppas över. En tid som har passerat ger Nu.
 * Ett gammalt värde med en plattform ({ platform, way }) blir en lista med en. */
export function readPrefs(raw: string | null, isFuture: (local: string) => boolean): PublishPrefs {
  let data: unknown;
  try {
    data = raw ? JSON.parse(raw) : null;
  } catch {
    return {};
  }
  if (!data || typeof data !== "object" || Array.isArray(data)) return {};
  const d = data as Record<string, unknown>;
  const prefs: PublishPrefs = {};
  const old = PLATFORMS.includes(d.platform as Platform) ? (d.platform as Platform) : null;
  const list = old ? [old] : Array.isArray(d.platforms) ? PLATFORMS.filter((p) => (d.platforms as unknown[]).includes(p)) : [];
  if (list.length) prefs.platforms = list;
  const rawWays = (old ? { [old]: d.way } : (d.ways ?? {})) as Record<string, unknown>;
  const ways = Object.fromEntries(list.filter((p) => WAYS.includes(rawWays[p] as Way)).map((p) => [p, rawWays[p] as Way]));
  if (Object.keys(ways).length) prefs.ways = ways;
  if (d.when === "senare" && typeof d.local === "string" && isFuture(d.local)) {
    prefs.when = "senare";
    prefs.local = d.local;
  }
  return prefs;
}
