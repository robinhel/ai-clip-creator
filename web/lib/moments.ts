import { SOURCE_COLOR, SOURCE_LABEL } from "./timeline";
import type { Moment, RunMode } from "./types";

export type MomentSort = "time" | "score";

export interface MomentView {
  sort: MomentSort;
  /** Visa bara ögonblick med den här signalen. null visar alla. */
  signal: string | null;
  /** Visa också avfärdade. */
  dismissed: boolean;
}

/** Ögonblicken som listan visar, i rätt ordning. Listan som kommer in ändras inte. */
export function shownMoments(moments: Moment[], view: MomentView): Moment[] {
  return moments
    .filter((m) => view.dismissed || m.status !== "avfardad")
    .filter((m) => view.signal == null || (m.signals[view.signal] ?? 0) > 0)
    .sort((a, b) => (view.sort === "score" ? b.score - a.score : 0) || a.start_s - b.start_s);
}

/** Signalerna som finns i listan, den vanligaste först. */
export function signalsIn(moments: Moment[]): string[] {
  const count = new Map<string, number>();
  for (const m of moments) for (const [s, share] of Object.entries(m.signals)) if (share > 0) count.set(s, (count.get(s) ?? 0) + 1);
  return [...count.entries()].sort((a, b) => b[1] - a[1]).map(([s]) => s);
}

/** De kryssade ögonblicken som går att klippa: bara de med status ny. */
export function clippable(moments: Moment[], checked: Set<number>): number[] {
  return moments.filter((m) => checked.has(m.id) && m.status === "ny").map((m) => m.id);
}

/** Alltid h:mm:ss, som "1:02:05". */
export function hms(s: number): string {
  const t = Math.floor(s);
  const mm = String(Math.floor((t % 3600) / 60)).padStart(2, "0");
  const ss = String(t % 60).padStart(2, "0");
  return `${Math.floor(t / 3600)}:${mm}:${ss}`;
}

/** Tiden i VOD:en och längden, som "1:00:00–1:00:45 (45 s)". */
export const span = (m: Moment) => `${hms(m.start_s)}–${hms(m.end_s)} (${Math.round(m.end_s - m.start_s)} s)`;

export const signalLabel = (s: string) => SOURCE_LABEL[s] ?? s;
export const signalColor = (s: string) => SOURCE_COLOR[s] ?? "#a3a3a3";

/** Lägena som stannar i ögonblickslistan i stället för att klippa. */
export const listsMoments = (mode: RunMode | undefined) => mode === "ogonblick" || mode === "sok";

/** Ingressen på ögonblickssidan, efter körningens läge. */
export const momentsIntro = (mode: RunMode | undefined) =>
  mode === "sok"
    ? "Moments that match your search. Check the ones you want and press Clip these."
    : "Claude picked these moments. Check the ones you want and press Clip these.";

export const QUERY_MAX = 200;

/** Varför sökfrågan inte går att skicka, eller null. Samma gräns som servern: 1-200 tecken. */
export function queryProblem(query: string): string | null {
  const q = query.trim();
  if (!q) return "Write what to search for.";
  return q.length > QUERY_MAX ? `The search can be at most ${QUERY_MAX} characters.` : null;
}

/** Listan med sökträffarna inlagda: nya läggs till, de som redan finns byts mot träffens version. */
export function mergeHits(moments: Moment[], hits: Moment[]): Moment[] {
  const byId = new Map(hits.map((h) => [h.id, h]));
  const known = new Set(moments.map((m) => m.id));
  return [...moments.map((m) => byId.get(m.id) ?? m), ...hits.filter((h) => !known.has(h.id))];
}

/** Träffarna överst i rankad ordning, sedan resten som de var. Träffar som filtret döljer hoppas över. */
export function hitsFirst(shown: Moment[], hitIds: number[]): Moment[] {
  const rank = new Map(hitIds.map((id, i) => [id, i]));
  const hits = shown.filter((m) => rank.has(m.id)).sort((a, b) => rank.get(a.id)! - rank.get(b.id)!);
  return [...hits, ...shown.filter((m) => !rank.has(m.id))];
}

/** Tiden i ett tidsfält som sekunder: "1:05", "1:02:03" eller "90". Tomt och skräp ger null. */
export function parseTime(text: string): number | null {
  const parts = text.trim().split(":");
  if (parts.length > 3 || !parts.every((p) => /^\d+$/.test(p))) return null;
  // Minuter och sekunder efter ett kolon har två siffror och är under 60.
  if (parts.slice(1).some((p) => p.length !== 2 || Number(p) >= 60)) return null;
  return parts.reduce((total, p) => total * 60 + Number(p), 0);
}
