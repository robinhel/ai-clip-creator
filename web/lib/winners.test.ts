import { describe, expect, it } from "vitest";
import { collectingText, ratioText, sortTraits } from "./winners";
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
