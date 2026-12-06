import { describe, expect, it } from "vitest";
import { experienceText, parseCreatorPoints } from "./scoutTrust";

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
