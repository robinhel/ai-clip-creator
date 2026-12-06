import type { PlanSlot, TodayResponse } from "./todayApi";

// Rena funktioner för startsidan "Idag". Testas i today.test.ts.

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

/** Dagens mål: inlägg i dag mot planerat. */
export function goalText(goal: TodayResponse["goal"]): string {
  if (goal.planned === 0) return "No posts planned today";
  if (goal.posted >= goal.planned) return `All ${goal.planned} posts done today`;
  return `${goal.posted} of ${goal.planned} posted today`;
}

/** Planen i tre grupper: förslag, schemalagda och de som väntar (inget klipp eller taket nått). */
export function groupPlan(slots: PlanSlot[]) {
  return {
    proposed: slots.filter((s) => s.state === "proposed"),
    scheduled: slots.filter((s) => s.state === "scheduled"),
    waiting: slots.filter((s) => s.state === "no_clip" || s.state === "full"),
  };
}

/** Tid kvar till deadline för att skicka in på Whop. */
export function timeLeft(deadline: string | null, now = Date.now()): string {
  if (!deadline) return "No deadline";
  const minutes = Math.floor((Date.parse(deadline) - now) / 60_000);
  if (minutes < 0) return "Deadline passed";
  if (minutes < 60) return `${minutes} min left`;
  if (minutes < 48 * 60) return `${Math.floor(minutes / 60)} h left`;
  return `${Math.floor(minutes / (24 * 60))} days left`;
}

const dayName = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", timeZone: "UTC" });

/** "Dec 11" för ett datum "YYYY-MM-DD". */
export const dateText = (day: string) => dayName.format(new Date(`${day}T00:00:00Z`));

/** Uppvärmningen: redo samma dag som ready_on. Datumen är "YYYY-MM-DD", så strängarna går att jämföra. */
export function readyText(readyOn: string, today: string): string {
  return readyOn <= today ? "Ready" : `Warming up until ${dateText(readyOn)}`;
}

const clock = new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: "Europe/Stockholm" });

/** Klockslaget i svensk tid, som paketens tider. */
export const timeText = (at: string) => clock.format(new Date(at));

/** Nästa steg på startsidan. Ett steg i taget, det viktigaste först. */
export function nextStep(t: TodayResponse): { text: string; href?: string } {
  if (t.plan.length === 0) return { text: "Add a channel pack so the app can plan your day.", href: "/setup?del=paket" };
  const groups = groupPlan(t.plan);
  if (groups.proposed.length > 0) return { text: "Schedule today's plan." };
  if (t.to_review > 0) return { text: `Review ${plural(t.to_review, "clip")}.`, href: "/queue?tab=granska" };
  if (t.to_submit.length > 0) return { text: `Submit ${plural(t.to_submit.length, "post")} on Whop.`, href: "/queue?tab=skicka-in" };
  const empty = t.plan.filter((s) => s.state === "no_clip").length;
  if (empty > 0) return { text: `Make more clips: ${plural(empty, "pack")} ${empty === 1 ? "has" : "have"} no clip today.`, href: "/create" };
  return { text: "All done for today." };
}
