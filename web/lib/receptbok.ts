// Receptboken: rena funktioner för sidan /receptbok. Recipe och lib/recipe.ts är editorns.
import type { BookPart, BookPartName, BookRecipe } from "./types";

export const MAX_CLIPS = 5;
export const MAX_FILE_BYTES = 100 * 1024 * 1024;

export const PART_LABEL: Record<BookPartName, string> = { hook: "Hook", setup: "Setup", tension: "Tension", payoff: "Payoff" };

const isWebLink = (line: string) => {
  try {
    return ["http:", "https:"].includes(new URL(line).protocol);
  } catch {
    return false;
  }
};

/** Länkarna i textfältet, en per rad. Tomma rader tas bort. 1 till 5 webbadresser, annars ett fel. */
export function parseLinks(text: string): { urls: string[] } | { error: string } {
  const urls = text.split("\n").map((l) => l.trim()).filter(Boolean);
  if (urls.length === 0) return { error: "Paste at least one link." };
  if (urls.length > MAX_CLIPS) return { error: `At most ${MAX_CLIPS} links at a time. You pasted ${urls.length}.` };
  const bad = urls.find((u) => !isWebLink(u));
  return bad ? { error: `This is not a web link: ${bad}` } : { urls };
}

/** Fel för filerna, eller null: 1 till 5 filer på högst 100 MB var. */
export function checkFiles(files: { name: string; size: number }[]): string | null {
  if (files.length === 0) return "Choose at least one file.";
  if (files.length > MAX_CLIPS) return `At most ${MAX_CLIPS} files at a time. You chose ${files.length}.`;
  const big = files.find((f) => f.size > MAX_FILE_BYTES);
  return big ? `${big.name} is larger than 100 MB.` : null;
}

const sec = (s: number) => String(Number(s.toFixed(1)));
export const spanText = (start: number, end: number) => `${sec(Math.max(0, start))}–${sec(end)}s`;

const clamp = (n: number) => Math.min(100, Math.max(0, n));

/** Delarna som andelar av klippet i procent, med etikett och tider. Tom utan längd. */
export function timeline(parts: BookPart[], length: number) {
  if (!(length > 0)) return [];
  return parts.map((p) => {
    const left = clamp((p.start / length) * 100);
    return {
      part: p.part,
      label: PART_LABEL[p.part] ?? p.part,
      what: p.what,
      left,
      width: clamp((p.end / length) * 100) - left,
      time: spanText(p.start, p.end),
    };
  });
}

/** Chattens gräns för ett meddelande, samma som MAX_MESSAGE i campaign/chat.py. */
export const MAX_MESSAGE = 1000;

/** En lista som text med semikolon. Ett gammalt eller skadat svar kan vara en sträng. */
export const joined = (v: string[] | string | null | undefined) => (Array.isArray(v) ? v.join("; ") : v ?? "");

/** Punkterna som lista. Ett gammalt eller skadat svar kan vara en sträng: den blir en punkt. */
export const points = (v: string[] | string | null | undefined) => (Array.isArray(v) ? v : v ? [v] : []);

/** Antalet klipp, och hur många som lyckades när något misslyckades: "2 of 3 clips". */
export function clipCount(clips: { error?: string | null }[]): string {
  const ok = clips.filter((c) => !c.error).length;
  const n = clips.length;
  return `${ok < n ? `${ok} of ` : ""}${n} ${n === 1 ? "clip" : "clips"}`;
}

const cut = (s: string, n: number) => (s.length > n ? `${s.slice(0, n - 1).trimEnd()}…` : s);

/** Meddelandet till kampanjens chatt: konceptet, annars det första klippet som lyckades. Alltid under MAX_MESSAGE. */
export function recipeMessage(recipe: BookRecipe): string {
  return cut(messageLines(recipe).join("\n"), MAX_MESSAGE - 1);
}

function messageLines(recipe: BookRecipe): string[] {
  const head = `Find moments in my streams that match the recipe "${cut(recipe.title, 100)}".`;
  const c = recipe.concept;
  if (c) {
    return [
      head,
      `What the clips have in common: ${cut(joined(c.common), 280)}.`,
      `What varies: ${cut(joined(c.varies), 220)}.`,
      `Why they are popular: ${cut(joined(c.why_popular), 200)}`,
    ];
  }
  const clip = recipe.clips.find((k) => !k.error && k.hook);
  if (!clip?.hook) return [head];
  const h = clip.hook;
  const parts = (clip.parts ?? []).map((p) => `${p.part} ${spanText(p.start, p.end)}: ${cut(p.what, 80)}`).join("; ");
  return [
    head,
    `Hook (first 2 seconds): picture: ${cut(h.visual, 120)}; sound: ${cut(h.audio, 120)}; text: ${cut(h.text, 120)}.`,
    `Moment type: ${cut(clip.moment_type ?? "unknown", 60)}. Arc: ${clip.arc ?? "other"}.`,
    parts && `Parts: ${cut(parts, 300)}.`,
  ].filter(Boolean);
}

/** Det som ska analyseras: filerna när några är valda, annars länkarna. Ett fel om något är fel. */
export function analysisInput<F extends { name: string; size: number }>(links: string, files: F[]): { files: F[] } | { urls: string[] } | { error: string } {
  if (files.length === 0) return parseLinks(links);
  const error = checkFiles(files);
  return error ? { error } : { files };
}
