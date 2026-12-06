import { describe, expect, it } from "vitest";
import { changesProgressText, collectingText, ratioText, sortTraits, traitValue } from "./winners";
import type { WinnerTraits } from "./types";

type Trait = WinnerTraits["traits"][number];
const trait = (value: string, share: number): Trait => ({ feature: "hook_type", value, winners: 1, total: 2, share });

describe("ratioText", () => {
  it("visar kvoten med en decimal och ×", () => {
    expect(ratioText(2.4)).toBe("2.4× faster than the campaign median");
    expect(ratioText(2)).toBe("2.0× faster than the campaign median");
    expect(ratioText(3.456)).toBe("3.5× faster than the campaign median");
  });
});

describe("sortTraits", () => {
  it("lägger högst andel först", () => {
    const sorted = sortTraits([trait("a", 0.1), trait("b", 0.5), trait("c", 0.3)]);
    expect(sorted.map((t) => t.value)).toEqual(["b", "c", "a"]);
  });
});

describe("collectingText", () => {
  it("visar samlar-texten under needed", () => {
    expect(collectingText({ n: 12, needed: 30, traits: [] })).toBe("Collecting, 12 of 30 posts measured");
  });
  it("är null när det finns nog med inlägg", () => {
    expect(collectingText({ n: 30, needed: 30, traits: [] })).toBeNull();
  });
});

describe("traitValue", () => {
  it("visar veckodagen som namn, 0 = måndag", () => {
    expect(traitValue("weekday", "0")).toBe("Monday");
    expect(traitValue("weekday", "6")).toBe("Sunday");
  });
  it("visar okänd veckodag och andra egenskaper som de är", () => {
    expect(traitValue("weekday", "7")).toBe("7");
    expect(traitValue("hour", "3")).toBe("3");
  });
});

describe("changesProgressText", () => {
  it("säger Collecting under needed", () => {
    expect(changesProgressText(12, 30)).toBe("Collecting, 12 of 30 clips.");
  });
  it("säger inte Collecting när målet är nått", () => {
    expect(changesProgressText(30, 30)).not.toMatch(/Collecting/);
    expect(changesProgressText(41, 30)).not.toMatch(/Collecting/);
  });
});
