import { describe, expect, it } from "vitest";
import { pickCampaign, runningCampaigns } from "./selectedCampaign";

const profiles = [
  { name: "av", active: false },
  { name: "arkiv", active: true, archived: true },
  { name: "timmy", active: true },
  { name: "lacy", active: true, archived: false },
];

describe("pickCampaign", () => {
  it("keeps the cookie's campaign when it is running", () => {
    expect(pickCampaign(profiles, "lacy")).toBe("lacy");
  });
  it("picks the first running one when the cookie points at one that is off", () => {
    expect(pickCampaign(profiles, "av")).toBe("timmy");
  });
  it("skips an archived campaign", () => {
    expect(pickCampaign(profiles, "arkiv")).toBe("timmy");
  });
  it("picks the first running one without a cookie", () => {
    expect(pickCampaign(profiles, null)).toBe("timmy");
  });
  it("is null when none is running", () => {
    expect(pickCampaign([{ name: "av", active: false }], "av")).toBeNull();
  });
});

describe("runningCampaigns", () => {
  it("treats a missing archived as false", () => {
    expect(runningCampaigns(profiles).map((p) => p.name)).toEqual(["timmy", "lacy"]);
  });
});
