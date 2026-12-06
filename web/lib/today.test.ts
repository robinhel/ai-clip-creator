import { afterEach, describe, expect, it } from "vitest";
import { goalText, groupPlan, nextStep, readyText, timeLeft } from "./today";
import { DEMO_OFF, demoFetch, resetDemo } from "./demo";
import type { PlanSlot, TodayResponse } from "./todayApi";

const slot = (state: PlanSlot["state"], pack_id: number): PlanSlot => ({
  pack_id,
  pack_name: `Pack ${pack_id}`,
  state,
  clip_id: state === "proposed" || state === "scheduled" ? 500 + pack_id : null,
  title: null,
  score: null,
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
  it("asks for more clips when a pack has none", () => {
    expect(nextStep(today({ plan: [slot("no_clip", 1)] }))).toEqual({ text: "Make more clips: 1 pack has no clip today.", href: "/create" });
  });
  it("says done when nothing waits", () => {
    expect(nextStep(today({ plan: [slot("scheduled", 1)] }))).toEqual({ text: "All done for today." });
  });
});

describe("demo mode", () => {
  afterEach(() => resetDemo());
  it("answers today, the plan and the packs from sample data", async () => {
    const t = await demoFetch<TodayResponse>("/campaign/today?profile=nova_plays");
    expect(t.plan.length).toBeGreaterThan(0);
    const packs = await demoFetch<{ packs: unknown[] }>("/campaign/packs?profile=nova_plays");
    expect(packs.packs.length).toBe(t.plan.length);
  });
  it("keeps scheduling and pack changes off", async () => {
    await expect(demoFetch("/campaign/plan/schedule", { method: "POST", body: "{}" })).rejects.toThrow(DEMO_OFF);
    await expect(demoFetch("/campaign/packs", { method: "POST", body: "{}" })).rejects.toThrow(DEMO_OFF);
  });
});
