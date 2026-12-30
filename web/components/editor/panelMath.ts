// Rena hjälpfunktioner för musik- och mediapanelen. Bara typimporter från @/lib, så att vitest kan köra dem utan alias.
import type { MediaFile, MediaTrack, MusicTrack, MusicTrackInfo, Recipe, SfxTrack } from "@/lib/recipe";
import { clamp } from "./editorMath";

/** Högst så här många spår av varje sort (samma gräns som servern). */
export const LIMITS = { music: 3, sfx: 60, media: 20 } as const;
export const TRACKS_MAX = 120;
const NAMES = { music: "music tracks", sfx: "sound effects", media: "images and videos" } as const;

/** Varför inget mer spår av sorten får plats. null: det får plats. */
export function limitText(recipe: Recipe, type: keyof typeof LIMITS): string | null {
  if (recipe.tracks.filter((tr) => tr.type === type).length >= LIMITS[type]) return `A clip can have at most ${LIMITS[type]} ${NAMES[type]}.`;
  return recipe.tracks.length >= TRACKS_MAX ? `A clip can have at most ${TRACKS_MAX} layers.` : null;
}

const IMAGE_S = 3; // en bild visas så här länge från spelhuvudet

const duration = (recipe: Recipe) => recipe.source.out - recipe.source.in;

/** Nästa lediga id med prefixet, till exempel m3 när m1 och m2 finns. */
export function nextId(recipe: Recipe, prefix: string): string {
  const pattern = new RegExp(`^${prefix}(\\d+)$`);
  return `${prefix}${Math.max(0, ...recipe.tracks.map((tr) => Number(pattern.exec(tr.id)?.[1] ?? 0))) + 1}`;
}

/** Receptet med låten som musikspår eller ljudeffekt vid tiden t. null: gränsen för spår är nådd. */
export function withSound(recipe: Recipe, song: MusicTrackInfo, t: number, type: "music" | "sfx"): Recipe | null {
  if (limitText(recipe, type)) return null;
  const start = clamp(t, 0, duration(recipe));
  const track: MusicTrack | SfxTrack =
    type === "music"
      ? { id: nextId(recipe, "m"), type, src: song.id, start, end: null, offset: 0, volume: 0.25, duck: true, fade_in: 0.5, fade_out: 1.0 }
      : { id: nextId(recipe, "s"), type, src: song.id, start, volume: 0.8 };
  return { ...recipe, tracks: [...recipe.tracks, track] };
}

/** Receptet med filen som mediaspår vid tiden t: en bild i 3 s, en video i sin längd, högst till klippets slut.
 * null: gränsen för mediaspår är nådd. */
export function withMedia(recipe: Recipe, file: MediaFile, t: number): Recipe | null {
  if (limitText(recipe, "media")) return null;
  const end = duration(recipe);
  const start = clamp(t, 0, end);
  const length = file.kind === "video" ? (file.duration_s ?? IMAGE_S) : IMAGE_S;
  const track: MediaTrack = {
    id: nextId(recipe, "b"),
    type: "media",
    kind: file.kind,
    src: file.src,
    start,
    end: Math.min(end, start + length),
    // split: mitt i klippets bild (0-960 av 1920). Mitten av bilden är skarven, och bakgrunden ligger överst.
    transform: { x: 0.5, y: recipe.layout.mode === "split" ? 0.25 : 0.5, scale: 1, rotate: 0, opacity: 1 },
  };
  return { ...recipe, tracks: [...recipe.tracks, track] };
}

export type SongForm = { file: File | null; title: string; license: string; bpm: string };

/** Felet i formuläret Add song, eller null. Licensen krävs, som på servern. */
export function songProblem(form: SongForm): string | null {
  if (!form.file) return "Choose an audio file.";
  if (!form.title.trim()) return "Write the song's title.";
  if (!form.license.trim()) return "Write the song's license.";
  const bpm = Number(form.bpm);
  if (form.bpm.trim() && !(Number.isFinite(bpm) && bpm > 0)) return "BPM must be a number above 0.";
  return null;
}
