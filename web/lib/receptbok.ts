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

/** Meddelandet till kampanjens chatt: konceptet, annars det första klippet som lyckades. */
export function recipeMessage(recipe: BookRecipe): string {
  const head = `Find moments in my streams that match the recipe "${recipe.title}".`;
  const c = recipe.concept;
  if (c) {
    return [head, `What the clips have in common: ${c.common.join("; ")}.`, `What varies: ${c.varies.join("; ")}.`, `Why they are popular: ${c.why_popular}`].join("\n");
  }
  const clip = recipe.clips.find((k) => !k.error && k.hook);
  if (!clip?.hook) return head;
  const parts = (clip.parts ?? []).map((p) => `${p.part} ${spanText(p.start, p.end)}: ${p.what}`).join("; ");
  return [
    head,
    `Hook (first 2 seconds): picture: ${clip.hook.visual}; sound: ${clip.hook.audio}; text: ${clip.hook.text}.`,
    `Moment type: ${clip.moment_type ?? "unknown"}. Arc: ${clip.arc ?? "other"}.`,
    parts && `Parts: ${parts}.`,
  ]
    .filter(Boolean)
    .join("\n");
}

/** Det som ska analyseras: filerna när några är valda, annars länkarna. Ett fel om något är fel. */
export function analysisInput<F extends { name: string; size: number }>(links: string, files: F[]): { files: F[] } | { urls: string[] } | { error: string } {
  if (files.length === 0) return parseLinks(links);
  const error = checkFiles(files);
  return error ? { error } : { files };
}
