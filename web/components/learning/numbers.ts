import type { CampaignLearning, Platform } from "@/lib/types";

type Post = CampaignLearning["views"][number];

/** Gränsen i kampanjens mål: ett klipp ska nå 2 000 visningar. */
export const GOAL_VIEWS = 2000;

/** Måndagen i veckan för tiden iso, i webbläsarens tid, som YYYY-MM-DD. Som veckorna i yes_rate_weeks. */
export function mondayOf(iso: string): string {
  const d = new Date(iso);
  d.setDate(d.getDate() - ((d.getDay() + 6) % 7));
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

/** Ett postat klipp med alla sina inlägg. views och likes är summan; url är inlägget med flest visningar. */
export interface PostedClip {
  clip_id: number;
  title: string;
  views: number;
  likes: number;
  url: string;
  platforms: Platform[];
  created: string | null;
}

/** Klippen med summan av sina inlägg. Ett klipps visningar är summan av dess inlägg, som i Viral formats. */
function byClip(posts: Post[]): PostedClip[] {
  const clips = new Map<number, PostedClip & { best: number }>();
  for (const p of posts) {
    const c = clips.get(p.clip_id) ?? { clip_id: p.clip_id, title: p.title, views: 0, likes: 0, url: p.url, platforms: [], created: p.created, best: -1 };
    c.views += p.views ?? 0;
    c.likes += p.likes ?? 0;
    if ((p.views ?? 0) > c.best) [c.best, c.url, c.created] = [p.views ?? 0, p.url, p.created];
    if (!c.platforms.includes(p.platform)) c.platforms.push(p.platform);
    clips.set(p.clip_id, c);
  }
  return [...clips.values()].map(({ best: _best, ...c }) => c);
}

/** De n postade klippen med flest visningar. Klipp utan visningar tas inte med. */
export function topClips(posts: Post[], n = 3): PostedClip[] {
  return byClip(posts)
    .filter((c) => c.views > 0)
    .sort((a, b) => b.views - a.views)
    .slice(0, n);
}

/** Visningarna per vecka, efter veckan inlägget kom ut. weeks är måndagarna, äldst först. */
export function viewsPerWeek(posts: Post[], weeks: string[]): { week: string; views: number }[] {
  const sums = new Map(weeks.map((w) => [w, 0]));
  for (const p of posts) {
    if (!p.created || p.views == null) continue;
    const week = mondayOf(p.created);
    if (sums.has(week)) sums.set(week, sums.get(week)! + p.views);
  }
  return weeks.map((week) => ({ week, views: sums.get(week)! }));
}

/** Andelen ja den här veckan och skillnaden mot förra veckan, i hela procent. Skillnaden tas mellan de rundade
 * talen, så att den stämmer med det som visas. null utan svar den här veckan. */
export function weekYes(weeks: CampaignLearning["yes_rate_weeks"]): { pct: number; diff: number | null } | null {
  const now = weeks.at(-1)?.yes_pct ?? null;
  if (now === null) return null;
  const before = weeks.at(-2)?.yes_pct ?? null;
  const pct = Math.round(now); // servern svarar med decimaler
  return { pct, diff: before === null ? null : pct - Math.round(before) };
}

/** Ett värde i profilen som text. Listor (hashtags) med kommatecken, inget värde som ett streck. */
export function valueText(value: unknown): string {
  if (Array.isArray(value)) return value.length ? value.join(", ") : "–";
  if (value == null || value === "") return "–";
  return typeof value === "object" ? JSON.stringify(value) : String(value);
}

/** Siffrorna överst i How it is going: ja den här veckan och ändringen mot förra, postade klipp, alla visningar,
 * och hur många klipp med visningar som nått 2 000. */
export function goingNumbers(learning: Pick<CampaignLearning, "yes_rate_weeks" | "views">) {
  const yes = weekYes(learning.yes_rate_weeks);
  const clips = byClip(learning.views);
  const withViews = clips.filter((c) => learning.views.some((p) => p.clip_id === c.clip_id && p.views != null));
  return {
    yesPct: yes?.pct ?? null,
    yesDiff: yes?.diff ?? null,
    posted: clips.length,
    views: clips.reduce((sum, c) => sum + c.views, 0),
    reached: withViews.filter((c) => c.views >= GOAL_VIEWS).length,
    withViews: withViews.length,
  };
}
