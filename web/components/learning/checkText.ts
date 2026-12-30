import type { Account, AccountFormat } from "@/lib/kontonApi";
import type { Suggestion } from "@/lib/suggestionsApi";
import type { CampaignLearning, ProfileChange } from "@/lib/types";
import { valueText } from "./numbers";
import { message } from "./shared";

type Checked = Pick<Account, "handle" | "checked_at">;
type ScoreCheck = NonNullable<CampaignLearning["score_check"]>;

/** Svaret på "Does the viral score work?" i en mening. */
export function scoreText({ state, n, needed }: Pick<ScoreCheck, "state" | "n" | "needed">): string {
  if (state === "too_few") return `Too few clips to say. ${n} of ${needed}.`;
  if (state === "works") return "Yes. Clips with a higher score got more views.";
  if (state === "backwards") return "No, the opposite. Clips with a higher score got fewer views.";
  return "Not so far. A higher score has not meant more views.";
}

/** Risken för slump (0 till 1) i hela procent. */
export const luckText = (p: number) => `Risk that this is luck: ${p < 0.01 ? "under 1" : Math.round(p * 100)}%`;

/** Poängen i en grupp, från och till. */
export function bandText({ score_min, score_max }: Pick<ScoreCheck["bands"][number], "score_min" | "score_max">): string {
  const [from, to] = [Math.round(score_min), Math.round(score_max)];
  return from === to ? `Score ${from}` : `Score ${from} to ${to}`;
}

/** Hur många gånger: "2.1x", och hela tal från tio, "673x". */
export const timesText = (times: number) =>
  `${times.toLocaleString("en-US", { maximumFractionDigits: times < 10 ? 1 : 0 })}x`;

const TREND = { tiring: "Slowing down", steady: "Steady", growing: "Growing" };

/** Andelen av det normala i ord. Från 1,13 som gånger. */
function shareText(ratio: number): string {
  if (ratio < 0.2) return "less than a fifth of what is normal";
  if (ratio < 0.29) return "about a quarter of what is normal";
  if (ratio < 0.42) return "about a third of what is normal";
  if (ratio < 0.63) return "about half of what is normal";
  if (ratio < 0.88) return "about three quarters of what is normal";
  if (ratio < 1.13) return "about what is normal";
  return `about ${timesText(ratio)} what is normal`;
}

/** De 10 nyaste mogna inläggen mot kontots normala. */
export const trendText = ({ state, ratio }: NonNullable<Account["trend"]>) =>
  `${TREND[state]}. The 10 newest posts that are at least 7 days old get ${shareText(ratio)}.`;

/** Kontrollen hämtade inget nytt: varje konto fanns redan, med samma tid. */
export const notFetched = (before: Checked[], after: Checked[]) =>
  after.every((a) => before.some((b) => b.handle === a.handle && b.checked_at === a.checked_at));

/** Titeltyperna från servern (hook_type i campaign/vinnare.py). */
const TITLES: Record<string, string> = {
  question: "Titles that ask a question",
  number: "Titles with a number",
  statement: "Titles without a question or a number",
};

function formatName({ feature, value }: Pick<AccountFormat, "feature" | "value">): string {
  if (feature === "title") return TITLES[value] ?? `Titles of the type ${value}`;
  if (value.startsWith("<")) return `Clips under ${value.slice(1)} s`;
  return value.endsWith("+") ? `Clips of ${value.slice(0, -1)} s or more` : `Clips of ${value} s`;
}

/** Ett format mot kontots normala: "Clips of 20-34 s get 2.1x normal". */
export const formatText = (f: Pick<AccountFormat, "feature" | "value" | "times">) => `${formatName(f)} get ${timesText(f.times)} normal`;

const LENGTHS = ["clip.min_seconds", "clip.max_seconds"];

/** Varför Ångra inte gick: serverns text. Krockar kortaste och längsta (_check_lengths i campaign/profiles_api.py) och
 * den andra längden har en ändring att ångra, säger den det i stället. */
export function undoError(key: string, changes: Pick<ProfileChange, "key" | "status">[], err: unknown): string {
  const text = message(err);
  const clash = text.startsWith("The app's shortest clip must be");
  const other = changes.some((c) => LENGTHS.includes(c.key) && c.key !== key && c.status === "active");
  return clash && other ? "Undo the other length first, then this one." : text;
}

const onOff = (value: unknown) => (typeof value === "boolean" ? (value ? "on" : "off") : valueText(value));

/** Förslaget som etikett, värdet i dag och det nya: "Clip length", "8-15 s", "17-37 s". */
export function suggestionText({ field, changes }: Pick<Suggestion, "field" | "changes">): { label: string; from: string; to: string } {
  const [first] = changes;
  if (field !== "length") {
    return { label: field === "cold_open" ? "Cold open" : "Hook style", from: onOff(first.old_value), to: onOff(first.new_value) };
  }
  const min = changes.find((c) => c.key === "clip.min_seconds");
  const max = changes.find((c) => c.key === "clip.max_seconds");
  if (min && max) return { label: "Clip length", from: `${min.old_value}-${max.old_value} s`, to: `${min.new_value}-${max.new_value} s` };
  return { label: min ? "Shortest clip" : "Longest clip", from: `${first.old_value} s`, to: `${first.new_value} s` };
}
