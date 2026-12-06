import { describe, expect, it } from "vitest";
import { baseText, GENRES, genreLabel } from "./genre";

describe("genreLabel", () => {
  it("names each genre and None", () => {
    expect(GENRES.map((g) => g.label)).toEqual(["None", "FPS", "GTA", "Talk and reactions"]);
    expect(genreLabel("prat")).toBe("Talk and reactions");
    expect(genreLabel(null)).toBe("None");
  });
});

describe("baseText", () => {
  it("counts the measured clips before there are rules", () => {
    expect(baseText({ measured: 12, needed: 50, rules: [] })).toBe("12 of 50 measured clips");
  });
  it("says nothing about the count when there are rules", () => {
    expect(baseText({ measured: 50, needed: 50, rules: [{ text: "Hook in 1 s", based_on: ["hook_s"] }] })).toBeNull();
  });
});
