import type { ExpectedPair, PlanSlot, TodayResponse } from "./todayApi";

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

/** Förslaget som visas, så att servern kan se om planen har ändrats innan den schemalägger. */
export const expectedPairs = (slots: PlanSlot[]): ExpectedPair[] =>
  slots.filter((s) => s.state === "proposed" && s.clip_id != null).map((s) => ({ pack_id: s.pack_id, clip_id: s.clip_id! }));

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
export function nextStep(t: TodayResponse, now = Date.now()): { text: string; href?: string } {
  if (t.plan.length === 0) return { text: "Add a channel pack so the app can plan your day.", href: "/setup?del=paket" };
  // En deadline inom 30 minuter går före allt annat. En som redan passerat hjälper det inte att skynda på.
  const urgent = t.to_submit.filter((s) => {
    const left = s.deadline ? Date.parse(s.deadline) - now : NaN;
    return left >= 0 && left <= 30 * 60_000;
  }).length;
  if (urgent > 0) return { text: `Submit ${plural(urgent, "post")} on Whop now: the deadline is in under 30 min.`, href: "/queue?tab=skicka-in" };
  const groups = groupPlan(t.plan);
  if (groups.proposed.length > 0) return { text: "Schedule today's plan." };
  if (t.to_review > 0) return { text: `Review ${plural(t.to_review, "clip")}.`, href: "/queue?tab=granska" };
  if (t.to_submit.length > 0) return { text: `Submit ${plural(t.to_submit.length, "post")} on Whop.`, href: "/queue?tab=skicka-in" };
  // En plats med reason väntar på något annat än klipp, till exempel uppvärmning.
  const empty = t.plan.filter((s) => s.state === "no_clip" && !s.reason).length;
  if (empty > 0) return { text: `Make more clips: ${plural(empty, "pack")} ${empty === 1 ? "has" : "have"} no clip today.`, href: "/create" };
  const reminders = t.plan.flatMap((s) => s.posts).filter((p) => p.reminder && p.status !== "done").length;
  if (reminders > 0) return { text: `Post ${plural(reminders, "reminder")} yourself.` };
  return { text: "All done for today." };
}
