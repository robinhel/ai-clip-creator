import type { WinnerTraits } from "./types";

/** Kvoten som text, med en decimal: "2.4× faster than the campaign median". */
export const ratioText = (ratio: number) => `${ratio.toFixed(1)}× faster than the campaign median`;

/** Egenskaperna med högst andel vinnare först. Ändrar inte listan. */
export const sortTraits = (traits: WinnerTraits["traits"]) => [...traits].sort((a, b) => b.share - a.share);

/** Samlar-texten när för få inlägg har en dom, annars null. */
export const collectingText = (t: WinnerTraits) => (t.n < t.needed ? `Collecting, ${t.n} of ${t.needed} posts measured` : null);

/** Egenskapernas namn i appen. Okända visas som de är. */
export const FEATURE_LABEL: Record<string, string> = {
  genre: "Genre",
  game: "Game",
  arc: "Arc",
  hook_type: "Hook type",
  length: "Length",
  cold_open: "Cold open",
  hour: "Time of day",
  weekday: "Weekday",
  account: "Account",
  platform: "Platform",
  recipe: "Recipe",
};

const WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];

/** Egenskapens värde i appen. Veckodagen kommer som "0" till "6" (0 = måndag) och visas som namn. */
export const traitValue = (feature: string, value: string) => (feature === "weekday" && WEEKDAYS[Number(value)]) || value;

/** Texten över stapeln i "What the app changed". Collecting bara tills needed klipp är mätta. */
export const changesProgressText = (measured: number, needed: number) =>
  measured < needed ? `Collecting, ${measured} of ${needed} clips.` : `${measured} of ${needed} clips measured. No pattern is strong enough for a change yet.`;
