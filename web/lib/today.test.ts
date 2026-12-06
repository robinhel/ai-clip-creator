import { afterEach, describe, expect, it } from "vitest";
import { expectedPairs, goalText, groupPlan, nextStep, readyText, timeLeft } from "./today";
import { DEMO_OFF, demoFetch, resetDemo } from "./demo";
import type { PlanSlot, TodayResponse } from "./todayApi";

const slot = (state: PlanSlot["state"], pack_id: number): PlanSlot => ({
  pack_id,
  pack_name: `Pack ${pack_id}`,
  state,
  clip_id: state === "proposed" || state === "scheduled" ? 500 + pack_id : null,
  title: null,
  score: null,
  reason: null,
  posts: [],
});

const today = (over: Partial<TodayResponse> = {}): TodayResponse => ({
  date: "2026-12-06",
  goal: { planned: 0, posted: 0 },
  plan: [],
  to_review: 0,
  to_submit: [],
  warming: [],
  winners: [],
  ...over,
});

describe("goalText", () => {
  it("says when nothing is planned", () => {
    expect(goalText({ planned: 0, posted: 0 })).toBe("No posts planned today");
  });
  it("counts posted of planned", () => {
    expect(goalText({ planned: 4, posted: 1 })).toBe("1 of 4 posted today");
  });
  it("says done when all are posted", () => {
    expect(goalText({ planned: 3, posted: 3 })).toBe("All 3 posts done today");
  });
});

describe("groupPlan", () => {
  it("puts proposed, scheduled and waiting slots in their own groups and keeps the order", () => {
    const g = groupPlan([slot("scheduled", 1), slot("proposed", 2), slot("no_clip", 3), slot("full", 4), slot("proposed", 5)]);
    expect(g.proposed.map((s) => s.pack_id)).toEqual([2, 5]);
    expect(g.scheduled.map((s) => s.pack_id)).toEqual([1]);
    expect(g.waiting.map((s) => s.pack_id)).toEqual([3, 4]);
  });
  it("gives empty groups for an empty plan", () => {
    expect(groupPlan([])).toEqual({ proposed: [], scheduled: [], waiting: [] });
  });
});

describe("timeLeft", () => {
  const now = Date.parse("2026-12-06T12:00:00Z");
  it("counts days when more than two days are left", () => {
    expect(timeLeft("2026-12-09T12:00:00Z", now)).toBe("3 days left");
  });
  it("counts hours under two days", () => {
    expect(timeLeft("2026-12-07T05:00:00Z", now)).toBe("17 h left");
  });
  it("counts minutes under one hour", () => {
    expect(timeLeft("2026-12-06T12:40:00Z", now)).toBe("40 min left");
  });
  it("says when the deadline has passed", () => {
    expect(timeLeft("2026-12-06T11:00:00Z", now)).toBe("Deadline passed");
  });
  it("handles a missing deadline", () => {
    expect(timeLeft(null, now)).toBe("No deadline");
  });
});

describe("readyText", () => {
  it("says warming up until the ready day", () => {
    expect(readyText("2026-12-11", "2026-12-06")).toBe("Warming up until Dec 11");
  });
  it("says ready on and after the ready day", () => {
    expect(readyText("2026-12-06", "2026-12-06")).toBe("Ready");
    expect(readyText("2026-12-01", "2026-12-06")).toBe("Ready");
  });
});

describe("nextStep", () => {
  it("asks for a channel pack when there are none", () => {
    expect(nextStep(today())).toEqual({ text: "Add a channel pack so the app can plan your day.", href: "/setup?del=paket" });
  });
  it("asks to schedule when the plan has proposals", () => {
    expect(nextStep(today({ plan: [slot("proposed", 1)], to_review: 3 })).text).toBe("Schedule today's plan.");
  });
  it("sends to the review tab when clips wait", () => {
    expect(nextStep(today({ plan: [slot("scheduled", 1)], to_review: 2 }))).toEqual({ text: "Review 2 clips.", href: "/queue?tab=granska" });
  });
  it("sends to the submit tab when posts wait for Whop", () => {
    const to_submit = [{ post_id: 1, clip_id: 2, platform: "youtube", url: "https://example.com/1", deadline: null }];
    expect(nextStep(today({ plan: [slot("scheduled", 1)], to_submit }))).toEqual({ text: "Submit 1 post on Whop.", href: "/queue?tab=skicka-in" });
  });
  it("puts a post with a deadline within 30 minutes before scheduling", () => {
    const now = Date.parse("2026-12-06T12:00:00Z");
    const soon = { post_id: 1, clip_id: 2, platform: "youtube", url: "https://example.com/1", deadline: "2026-12-06T12:20:00Z" };
    const later = { ...soon, post_id: 3, deadline: "2026-12-06T15:00:00Z" };
    expect(nextStep(today({ plan: [slot("proposed", 1)], to_submit: [soon, later] }), now)).toEqual({
      text: "Submit 1 post on Whop now: the deadline is in under 30 min.",
      href: "/queue?tab=skicka-in",
    });
    expect(nextStep(today({ plan: [slot("proposed", 1)], to_submit: [later] }), now).text).toBe("Schedule today's plan.");
  });
  it("does not ask for clips for a slot that waits for another reason", () => {
    const warming = { ...slot("no_clip", 1), reason: "YouTube is warming up until 2026-12-08." };
    expect(nextStep(today({ plan: [warming] }))).toEqual({ text: "All done for today." });
  });
  it("asks for more clips when a pack has none", () => {
    expect(nextStep(today({ plan: [slot("no_clip", 1)] }))).toEqual({ text: "Make more clips: 1 pack has no clip today.", href: "/create" });
  });
  it("says done when nothing waits", () => {
    expect(nextStep(today({ plan: [slot("scheduled", 1)] }))).toEqual({ text: "All done for today." });
  });
  it("asks Robin to post the reminders himself", () => {
    const post = (status: string, reminder: boolean) => ({ platform: "tiktok" as const, account: "t", label: "T", at: "2026-12-06T14:00:00+01:00", status, post_id: 1, reminder });
    const reminded = { ...slot("scheduled", 1), posts: [post("reminded", true), post("waiting", false)] };
    expect(nextStep(today({ plan: [reminded, { ...slot("scheduled", 2), posts: [post("waiting", true)] }] }))).toEqual({ text: "Post 2 reminders yourself." });
    expect(nextStep(today({ plan: [{ ...reminded, posts: [post("done", true)] }] }))).toEqual({ text: "All done for today." });
  });
});

describe("expectedPairs", () => {
  it("sends the pack and clip of each proposed slot that is shown", () => {
    expect(expectedPairs([slot("scheduled", 1), slot("proposed", 2), slot("no_clip", 3), slot("proposed", 4)])).toEqual([
      { pack_id: 2, clip_id: 502 },
      { pack_id: 4, clip_id: 504 },
    ]);
  });
});

describe("demo mode", () => {
  afterEach(() => resetDemo());
  it("answers today, the plan and the packs from sample data", async () => {
    const t = await demoFetch<TodayResponse>("/campaign/today?profile=nova_plays");
    expect(t.plan.length).toBeGreaterThan(0);
    const packs = await demoFetch<{ packs: unknown[] }>("/campaign/packs?profile=nova_plays");
    expect(packs.packs.length).toBe(t.plan.length);
    expect(t.plan.every((s) => s.reason === null)).toBe(true);
  });
  it("keeps scheduling and pack changes off", async () => {
    await expect(demoFetch("/campaign/plan/schedule", { method: "POST", body: "{}" })).rejects.toThrow(DEMO_OFF);
    await expect(demoFetch("/campaign/packs", { method: "POST", body: "{}" })).rejects.toThrow(DEMO_OFF);
  });
});
