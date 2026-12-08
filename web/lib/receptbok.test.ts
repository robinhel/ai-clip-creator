import { describe, expect, it } from "vitest";
import { analysisInput, checkFiles, MAX_FILE_BYTES, parseLinks, recipeMessage, timeline } from "./receptbok";
import type { BookClip, BookRecipe } from "./types";

describe("parseLinks", () => {
  it("tar 1 till 5 länkar, en per rad, och tar bort tomma rader och mellanslag", () => {
    expect(parseLinks("  https://www.tiktok.com/@a/video/1 \n\n https://youtu.be/x\n")).toEqual({
      urls: ["https://www.tiktok.com/@a/video/1", "https://youtu.be/x"],
    });
  });

  it("ger fel utan länkar", () => {
    expect(parseLinks(" \n ")).toHaveProperty("error");
  });

  it("ger fel för fler än 5 länkar", () => {
    const six = Array.from({ length: 6 }, (_, i) => `https://youtu.be/${i}`).join("\n");
    expect(parseLinks(six)).toHaveProperty("error");
    expect("urls" in parseLinks(six.split("\n").slice(0, 5).join("\n"))).toBe(true);
  });

  it("ger fel för en rad som inte är en webbadress, och nämner raden", () => {
    const out = parseLinks("https://youtu.be/x\ninte en länk");
    expect("error" in out && out.error).toContain("inte en länk");
    expect(parseLinks("ftp://example.com/a")).toHaveProperty("error");
  });
});

describe("checkFiles", () => {
  const file = (size: number) => ({ name: "a.mp4", size });
  it("godtar 1 till 5 filer på högst 100 MB", () => {
    expect(checkFiles([file(MAX_FILE_BYTES)])).toBeNull();
    expect(checkFiles(Array.from({ length: 5 }, () => file(1)))).toBeNull();
  });
  it("ger fel för 0 eller 6 filer och för en för stor fil", () => {
    expect(checkFiles([])).not.toBeNull();
    expect(checkFiles(Array.from({ length: 6 }, () => file(1)))).not.toBeNull();
    expect(checkFiles([file(MAX_FILE_BYTES + 1)])).toContain("a.mp4");
  });
});

describe("timeline", () => {
  it("ger bredd och läge i procent av längden, med etikett och tider", () => {
    const parts = timeline(
      [
        { part: "hook", start: 0, end: 2, what: "" },
        { part: "setup", start: 2, end: 10, what: "" },
        { part: "tension", start: 10, end: 16, what: "" },
        { part: "payoff", start: 16, end: 20, what: "" },
      ],
      20
    );
    expect(parts.map((p) => [p.label, p.left, p.width, p.time])).toEqual([
      ["Hook", 0, 10, "0–2s"],
      ["Setup", 10, 40, "2–10s"],
      ["Tension", 50, 30, "10–16s"],
      ["Payoff", 80, 20, "16–20s"],
    ]);
  });

  it("avrundar tiderna till en decimal och håller sig inom 0 till 100", () => {
    const [p] = timeline([{ part: "hook", start: -1, end: 2.345, what: "" }], 2);
    expect([p.left, p.width, p.time]).toEqual([0, 100, "0–2.3s"]);
  });

  it("ger en tom lista utan längd", () => {
    expect(timeline([{ part: "hook", start: 0, end: 2, what: "" }], 0)).toEqual([]);
  });
});

describe("recipeMessage", () => {
  const clip: BookClip = {
    source: { url: "https://youtu.be/x", filename: null, title: "Big win", platform: "youtube", duration_s: 30, views: 1000, views_per_day: null, outlier: null, thumbs: 0 },
    error: null,
    hook: { visual: "face close-up", audio: "loud scream", text: "NO WAY" },
    moment_type: "big win",
    arc: "calm_to_hype",
    parts: [
      { part: "hook", start: 0, end: 2, what: "the scream" },
      { part: "payoff", start: 2, end: 20, what: "the win" },
    ],
    length_s: 20,
  };
  const recipe: BookRecipe = {
    id: 12, created_at: "2026-12-08T10:00:00Z", profile: "tjr", streamer: "tjr", genre: null, title: "Calm call before the big win",
    status: "done", step: null, error: null, clips: [clip], concept: null, cost_usd: 0,
  };

  it("använder konceptet när det finns", () => {
    const text = recipeMessage({ ...recipe, concept: { common: ["fast hook", "a big win"], varies: ["the game"], why_popular: "Pure joy." } });
    expect(text).toContain("Calm call before the big win");
    expect(text).toContain("fast hook; a big win");
    expect(text).toContain("the game");
    expect(text).toContain("Pure joy.");
    expect(text).not.toContain("face close-up");
  });

  it("använder annars det första klippet som lyckades: hook, moment_type, arc och delarna", () => {
    const failed: BookClip = { source: { ...clip.source, title: "Broken" }, error: "Could not download." };
    const text = recipeMessage({ ...recipe, clips: [failed, clip] });
    for (const part of ["face close-up", "loud scream", "NO WAY", "big win", "calm_to_hype", "hook 0–2s: the scream", "payoff 2–20s: the win"]) {
      expect(text).toContain(part);
    }
  });
});

describe("analysisInput", () => {
  it("tar filerna före länkarna, och länkarna utan filer", () => {
    const f = { name: "a.mp4", size: 1 };
    expect(analysisInput("inte en länk", [f])).toEqual({ files: [f] });
    expect(analysisInput("https://youtu.be/x", [])).toEqual({ urls: ["https://youtu.be/x"] });
    expect(analysisInput("", [{ name: "big.mp4", size: MAX_FILE_BYTES + 1 }])).toHaveProperty("error");
  });
});
