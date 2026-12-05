import type { Moment } from "./types";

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

// Samma namn och färger som i SignalTimeline, där de inte är exporterade.
const SIGNAL: Record<string, [label: string, color: string]> = {
  existing_clip: ["viewer clip", "#f5b83d"],
  clip_command: ["!clip in chat", "#fb923c"],
  chat_density: ["chat peak", "#7c5cff"],
  transcript_hype: ["hype words", "#f472b6"],
  audio_energy: ["loud audio", "#38bdf8"],
  scene_change: ["picture cut", "#a3a3a3"],
  transcript_sample: ["sample", "#525252"],
};

export const signalLabel = (s: string) => SIGNAL[s]?.[0] ?? s;
export const signalColor = (s: string) => SIGNAL[s]?.[1] ?? "#a3a3a3";
