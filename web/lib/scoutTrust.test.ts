import { describe, expect, it } from "vitest";
import { creatorName, experienceText, keepOrder, parseCreatorPoints } from "./scoutTrust";

describe("parseCreatorPoints", () => {
  it("accepts whole numbers 0 to 20", () => {
    expect(parseCreatorPoints("0")).toBe(0);
    expect(parseCreatorPoints(" 12 ")).toBe(12);
    expect(parseCreatorPoints("20")).toBe(20);
  });

  it("refuses empty, decimals and numbers outside 0 to 20", () => {
    for (const text of ["", " ", "21", "-1", "2.5", "abc"]) expect(parseCreatorPoints(text)).toBeUndefined();
  });
});

describe("experienceText", () => {
  it("lists paid, rejected and unpaid", () => {
    expect(experienceText({ paid: 3, rejected: 1, unpaid: 0, banned: false })).toBe("3 paid, 1 rejected, 0 unpaid");
  });
});

describe("keepOrder", () => {
  const c = (ref: string) => ({ ref });

  it("keeps the old order after a correction, even if the scores changed", () => {
    expect(keepOrder([c("a"), c("b"), c("c")], [c("c"), c("a"), c("b")]).map((x) => x.ref)).toEqual(["a", "b", "c"]);
  });

  it("puts new cards last and drops cards that are gone", () => {
    expect(keepOrder([c("a"), c("b"), c("c")], [c("d"), c("c"), c("a")]).map((x) => x.ref)).toEqual(["a", "c", "d"]);
  });

  it("uses the new objects, not the old ones", () => {
    const fresh = { ref: "a", score: 9 };
    expect(keepOrder([{ ref: "a", score: 1 }], [fresh])[0]).toBe(fresh);
  });
});

describe("creatorName", () => {
  it("hides cr- for a creator from Content Rewards", () => {
    expect(creatorName("cr-acme")).toBe("acme");
  });

  it("shows a Twitch login as it is", () => {
    expect(creatorName("skiimasktimmy")).toBe("skiimasktimmy");
    expect(creatorName("acr-x")).toBe("acr-x");
  });
});
