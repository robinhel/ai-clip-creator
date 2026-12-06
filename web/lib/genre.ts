import type { Genre, GenreStatus } from "./types";

/** Genrerna att välja i kampanjen. null är ingen genre: då gäller bara det gemensamma lagret. */
export const GENRES: { id: Genre | null; label: string }[] = [
  { id: null, label: "None" },
  { id: "fps", label: "FPS" },
  { id: "gta", label: "GTA" },
  { id: "prat", label: "Talk and reactions" },
  { id: "irl", label: "IRL and lifestyle" },
];

export const genreLabel = (genre: Genre | null) => GENRES.find((g) => g.id === genre)?.label ?? genre ?? "None";

/** Grundens läge innan den har regler, som "12 of 50 measured clips". null när reglerna finns. */
export const baseText = (s: Pick<GenreStatus, "measured" | "needed" | "rules">) =>
  s.rules.length ? null : `${s.measured} of ${s.needed} measured clips`;

/** Genreförslaget gäller bara om fältet fortfarande har länken som frågades. Ett sent svar ignoreras. */
export const suggestionFits = (askedUrl: string, currentUrl: string) => askedUrl === currentUrl.trim();
