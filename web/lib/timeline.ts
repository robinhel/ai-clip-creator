// The signal timeline on a project page: GET /campaign/runs/{id}/timeline, and where everything goes in the drawing.

/** A candidate moment: the window around it, its score 1–100 and how many events of each signal it holds. */
export interface TimelineCandidate {
  start_s: number;
  end_s: number;
  score: number;
  sources: string[];
  breakdown: Record<string, number>;
}

export interface TimelinePick {
  start_s: number;
  end_s: number;
  title: string;
}

/** GET /campaign/runs/{id}/timeline. Values in chat_density and audio_energy are 0–1. */
export interface Timeline {
  /** Optional: the demo data has neither. */
  vod_id?: string;
  /** True when the VOD's mp4 is still in work/, so the timeline can play it. */
  has_video?: boolean;
  duration_s: number;
  chat_density: [number, number][];
  /** Empty when the audio signal was not computed for the VOD. */
  audio_energy: [number, number][];
  hype: number[];
  viewer_clips: number[];
  candidates: TimelineCandidate[];
  picks: TimelinePick[];
}

export interface PickBox {
  x: number;
  width: number;
  title: string;
  /** "0:41:10–0:41:55" */
  time: string;
  /** Picks in the right part of the VOD have their label to the left, so that it stays inside. */
  anchor: "start" | "end";
  /** False when the label would run into another one; the title then shows on hover. */
  showLabel: boolean;
}

export interface TimelineLayout {
  chatLine: string;
  chatArea: string;
  audioLine: string;
  hype: number[];
  viewerClips: number[];
  picks: PickBox[];
  ticks: { x: number; label: string }[];
}

const TICK_STEPS = [60, 300, 600, 900, 1800, 3600, 7200, 14_400];
const MAX_TICKS = 8;
const MIN_PICK_WIDTH = 4;
// A label is about 6.5 px per letter in a plot about 900 px wide, at most 22 % of it (max-w-[22%]).
const LABEL_UNITS_PER_CHAR = 7.2;
const LABEL_MAX = 0.22;
const LABEL_GAP = 12;

/** "h:mm", as on the time axis. */
export function hm(seconds: number): string {
  const minutes = Math.floor(seconds / 60);
  return `${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, "0")}`;
}

/** "h:mm:ss" */
export function hms(seconds: number): string {
  const s = Math.floor(seconds);
  return `${hm(s)}:${String(s % 60).padStart(2, "0")}`;
}

const num = (v: number) => String(Math.round(v * 10) / 10);

function line(points: [number, number][], x: (t: number) => number, height: number): string {
  return points.map(([t, v], i) => `${i ? "L" : "M"}${num(x(t))},${num(height - v * height)}`).join(" ");
}

/** The second at point `x` in a plot `width` wide, kept inside 0..duration. */
export function timeAt(x: number, width: number, duration: number): number {
  if (width <= 0) return 0;
  return Math.min(Math.max((x / width) * duration, 0), duration);
}

/** "play" when the VOD can be played, "gone" when its file was deleted, "off" in the demo (no has_video). */
export function playState(data: Timeline): "play" | "gone" | "off" {
  if (data.has_video === false) return "gone";
  return data.has_video && data.vod_id ? "play" : "off";
}

/** Where everything in the timeline goes, in a plot `width` wide and `height` high. */
export function timelineLayout(data: Timeline, { width, height }: { width: number; height: number }): TimelineLayout {
  const d = data.duration_s;
  const x = (t: number) => (d > 0 ? (Math.min(Math.max(t, 0), d) / d) * width : 0);
  if (d <= 0) return { chatLine: "", chatArea: "", audioLine: "", hype: [], viewerClips: [], picks: [], ticks: [] };

  const chatLine = line(data.chat_density, x, height);
  const chat = data.chat_density;
  const chatArea = chat.length
    ? `${chatLine} L${num(x(chat[chat.length - 1][0]))},${height} L${num(x(chat[0][0]))},${height} Z`
    : "";

  const step = TICK_STEPS.find((s) => Math.floor(d / s) + 1 <= MAX_TICKS) ?? TICK_STEPS[TICK_STEPS.length - 1];
  const ticks = Array.from({ length: Math.floor(d / step) + 1 }, (_, i) => ({ x: x(i * step), label: hm(i * step) }));

  const picks = data.picks.map((p): PickBox => {
    const w = Math.max(MIN_PICK_WIDTH, x(p.end_s) - x(p.start_s));
    const left = Math.min(x(p.start_s), width - w);
    return {
      x: left,
      width: w,
      title: p.title,
      time: `${hms(p.start_s)}–${hms(p.end_s)}`,
      anchor: left + w / 2 > width * 0.7 ? "end" : "start",
      showLabel: true,
    };
  });
  // Left to right: a label that overlaps one already shown is hidden.
  const shown: [number, number][] = [];
  for (const p of [...picks].sort((a, b) => a.x - b.x)) {
    const w = Math.min(p.title.length * LABEL_UNITS_PER_CHAR, width * LABEL_MAX);
    const from = p.anchor === "start" ? p.x : p.x + p.width - w;
    const span: [number, number] = [from - LABEL_GAP, from + w + LABEL_GAP];
    p.showLabel = !shown.some(([a, b]) => span[0] < b && a < span[1]);
    if (p.showLabel) shown.push(span);
  }

  return {
    chatLine,
    chatArea,
    audioLine: line(data.audio_energy, x, height),
    hype: data.hype.map(x),
    viewerClips: data.viewer_clips.map(x),
    picks,
    ticks,
  };
}

/** Signalernas namn och färger, i tidslinjen och i ögonblickslistan. */
export const SOURCE_LABEL: Record<string, string> = {
  existing_clip: "viewer clip",
  clip_command: "!clip in chat",
  chat_density: "chat peak",
  transcript_hype: "hype words",
  audio_energy: "loud audio",
  scene_change: "picture cut",
  transcript_sample: "sample",
  search: "search match",
};
export const SOURCE_COLOR: Record<string, string> = {
  existing_clip: "#f5b83d",
  clip_command: "#fb923c",
  chat_density: "#7c5cff",
  transcript_hype: "#f472b6",
  audio_energy: "#38bdf8",
  scene_change: "#a3a3a3",
  transcript_sample: "#525252",
  search: "#34d399",
};
