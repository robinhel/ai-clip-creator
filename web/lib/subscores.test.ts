import { describe, expect, it } from "vitest";
import { arcName, scoreTitle, shownSubscores } from "./subscores";

const old = { hook: 20, engagement: 15, value: 10, shareability: 12 };
const fresh = { ...old, story: 18, payoff: 14, arc: 16, opening: 11, narrative: 14, arc_type: "cocky_fail" };

describe("shownSubscores", () => {
  it("shows the four old subscores for an old clip", () => {
    expect(shownSubscores(old).map((s) => [s.label, s.points])).toEqual([
      ["Hook", 20],
      ["Engagement", 15],
      ["Value", 10],
      ["Shareability", 12],
    ]);
  });
  it("adds Story, Arc and Opening after Hook when they exist", () => {
    expect(shownSubscores(fresh).map((s) => [s.label, s.points])).toEqual([
      ["Hook", 20],
      ["Story", 14],
      ["Arc", 16],
      ["Opening", 11],
      ["Engagement", 15],
      ["Value", 10],
      ["Shareability", 12],
    ]);
  });
  it("says Story is the lowest of hook, story and payoff", () => {
    expect(shownSubscores(fresh).find((s) => s.label === "Story")?.title).toBe("The lowest of hook (20), story (18) and payoff (14).");
  });
  it("names the arc, but not when it is none", () => {
    expect(shownSubscores(fresh).find((s) => s.label === "Arc")?.hint).toBe("Cocky to fail");
    expect(shownSubscores({ ...fresh, arc_type: "none" }).find((s) => s.label === "Arc")?.hint).toBeUndefined();
  });
  it("shows only the new parts that exist", () => {
    expect(shownSubscores({ ...old, arc: 9 }).map((s) => s.label)).toEqual(["Hook", "Arc", "Engagement", "Value", "Shareability"]);
  });
});

describe("arcName", () => {
  it("names each arc as in the plan's table", () => {
    expect(arcName("underdog_comeback")).toBe("Underdog to comeback");
    expect(arcName("cocky_fail")).toBe("Cocky to fail");
    expect(arcName("calm_chaos")).toBe("Calm to chaos");
    expect(arcName("frustration_breakthrough")).toBe("Frustration to breakthrough");
    expect(arcName("expectation_shock")).toBe("Expectation to shock");
  });
  it("gives null for none, a missing or an unknown arc", () => {
    expect(arcName("none")).toBeNull();
    expect(arcName(undefined)).toBeNull();
    expect(arcName("other")).toBeNull();
  });
});

describe("scoreTitle", () => {
  it("keeps the old text for an old clip", () => {
    expect(scoreTitle(old)).toBe("The score is the sum of the subscores, adjusted against the other clips in the same video.");
  });
  it("explains the story weight when the new parts exist", () => {
    expect(scoreTitle(fresh)).toBe(
      "The score is (2 × story + engagement + value + shareability + arc) × 100 / 150, adjusted against the other clips in the same video."
    );
  });
});
