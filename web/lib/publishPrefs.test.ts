import { describe, expect, it } from "vitest";
import { readPrefs } from "./publishPrefs";

const future = (local: string) => local >= "2026-11-27";

describe("readPrefs", () => {
  it("läser plattformar, sätt per plattform, när och tid", () => {
    const raw = JSON.stringify({
      platforms: ["tiktok", "youtube_shorts"],
      ways: { tiktok: "direkt", youtube_shorts: "sjalv" },
      when: "senare",
      local: "2026-11-28T18:00",
    });
    expect(readPrefs(raw, future)).toEqual({
      platforms: ["tiktok", "youtube_shorts"],
      ways: { tiktok: "direkt", youtube_shorts: "sjalv" },
      when: "senare",
      local: "2026-11-28T18:00",
    });
  });

  it("läser ett gammalt sparat värde med en plattform som en lista med en", () => {
    const raw = JSON.stringify({ platform: "tiktok", way: "direkt", when: "senare", local: "2026-11-28T18:00" });
    expect(readPrefs(raw, future)).toEqual({ platforms: ["tiktok"], ways: { tiktok: "direkt" }, when: "senare", local: "2026-11-28T18:00" });
  });

  it("struntar i en tid som har passerat, och då blir det Nu", () => {
    const raw = JSON.stringify({ platform: "tiktok", way: "direkt", when: "senare", local: "2026-11-01T18:00" });
    expect(readPrefs(raw, future)).toEqual({ platforms: ["tiktok"], ways: { tiktok: "direkt" } });
  });

  it("struntar i okända värden och trasig JSON", () => {
    expect(readPrefs(JSON.stringify({ platform: "myspace", way: "fax", when: "igår" }), future)).toEqual({});
    expect(readPrefs(JSON.stringify({ platforms: ["myspace", "tiktok"], ways: { tiktok: "fax", myspace: "sjalv" } }), future)).toEqual({
      platforms: ["tiktok"],
    });
    expect(readPrefs("{inte json", future)).toEqual({});
    expect(readPrefs(null, future)).toEqual({});
    expect(readPrefs("[1]", future)).toEqual({});
  });
});
