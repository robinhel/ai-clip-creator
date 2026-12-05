import { describe, expect, it } from "vitest";
import type { Recipe, TextTrack } from "@/lib/recipe";
import {
  isCut,
  locate,
  moveIn,
  outputAt,
  pageAt,
  restoreSpan,
  snapCenter,
  splitTrack,
  toPixels,
  wordColor,
  wordState,
  wordsToCuts,
} from "./editorMath";

const words = [
  { start: 0, end: 0.5 },
  { start: 0.6, end: 1.0 },
  { start: 1.2, end: 1.6 },
  { start: 2.0, end: 2.4 },
];

describe("isCut", () => {
  it("räknar ordet som struket när mer än halva ligger i cuts", () => {
    expect(isCut({ start: 0, end: 1 }, [{ start: 0.4, end: 1 }])).toBe(true);
    expect(isCut({ start: 0, end: 1 }, [{ start: 0.5, end: 1 }])).toBe(false);
  });
});

describe("wordsToCuts", () => {
  it("gör ord i följd till ett intervall och ensamma ord till egna", () => {
    expect(wordsToCuts(words, [1, 0, 3])).toEqual([
      { start: 0, end: 1.0, why: "ord" },
      { start: 2.0, end: 2.4, why: "ord" },
    ]);
  });
});

describe("restoreSpan", () => {
  it("delar ett cut som täcker ordet och lämnar andra", () => {
    const cuts = [
      { start: 0, end: 2, why: "ord" as const },
      { start: 3, end: 4, why: "paus" as const },
    ];
    expect(restoreSpan(cuts, { start: 0.6, end: 1.0 })).toEqual([
      { start: 0, end: 0.6, why: "ord" },
      { start: 1.0, end: 2, why: "ord" },
      { start: 3, end: 4, why: "paus" },
    ]);
  });
});

describe("locate och outputAt", () => {
  const pieces = [
    [5, 6],
    [0, 2],
    [3, 4],
  ] as const;
  it("hittar biten för den färdiga tiden och tillbaka", () => {
    expect(locate([...pieces], 0.5)).toEqual({ index: 0, rel: 5.5 });
    expect(locate([...pieces], 2.5)).toEqual({ index: 1, rel: 1.5 });
    expect(locate([...pieces], 3.5)).toEqual({ index: 2, rel: 3.5 });
    expect(locate([...pieces], 99)).toEqual({ index: 2, rel: 4 });
    expect(outputAt([...pieces], 2, 3.5)).toBeCloseTo(3.5);
    expect(outputAt([...pieces], 1, 1.5)).toBeCloseTo(2.5);
  });
});

describe("pageAt", () => {
  const pages = [[[words[0], words[1]]], [[words[2]]], [[words[3]]]];
  it("visar sidan till nästa sidas start, högst 0,8 s efter sista ordet", () => {
    expect(pageAt(pages, 0.1)).toBe(pages[0]);
    expect(pageAt(pages, 1.1)).toBe(pages[0]);
    expect(pageAt(pages, 1.3)).toBe(pages[1]);
    expect(pageAt(pages, 3.1)).toBe(pages[2]);
    expect(pageAt(pages, 3.3)).toBeNull();
  });
});

describe("wordState och wordColor", () => {
  const style = { spoken: "#fff", active: "#ff0", upcoming: "#aaa" };
  it("ger rätt läge och färg för varje animation", () => {
    expect(wordState(words, 1, 0.3)).toBe("upcoming");
    expect(wordState(words, 1, 0.7)).toBe("active");
    expect(wordState(words, 1, 1.3)).toBe("said");
    expect(wordColor("said", style, "word-highlight")).toBe("#fff");
    expect(wordColor("upcoming", style, "word-highlight")).toBe("#aaa");
    expect(wordColor("said", style, "karaoke")).toBe("#ff0");
    expect(wordColor("upcoming", style, "word-by-word")).toBeNull();
    expect(wordColor("active", style, "word-highlight", "#f00")).toBe("#f00");
  });
});

describe("splitTrack", () => {
  const track = { id: "t1", type: "text", text: "hej", start: 1, end: 5 } as unknown as TextTrack;
  it("delar vid tiden och ger nytt id", () => {
    const parts = splitTrack(track, 3, 10, "t2");
    expect(parts?.[0]).toMatchObject({ id: "t1", start: 1, end: 3 });
    expect(parts?.[1]).toMatchObject({ id: "t2", start: 3, end: 5 });
    expect(splitTrack(track, 6, 10, "t2")).toBeNull();
  });
});

describe("moveIn", () => {
  it("flyttar cuts, ord och fria textlager så att de ligger kvar i källan", () => {
    const recipe = {
      source: { in: 10, out: 20 },
      cuts: [
        { start: 0.5, end: 1, why: "ord" },
        { start: 4, end: 5, why: "ord" },
      ],
      cold_open: null,
      tracks: [
        { id: "captions", type: "captions", words: [{ text: "a", start: 3, end: 3.5 }] },
        { id: "t1", type: "text", text: "x", start: 4, end: 6 },
        { id: "rubrik", type: "text", role: "headline", text: "h" },
      ],
    } as unknown as Recipe;
    const next = moveIn(recipe, 12) as unknown as {
      source: { in: number };
      cuts: unknown[];
      tracks: { words?: unknown[]; start?: number; end?: number }[];
    };
    expect(next.source.in).toBe(12);
    expect(next.cuts).toEqual([{ start: 2, end: 3, why: "ord" }]);
    expect(next.tracks[0].words).toEqual([{ text: "a", start: 1, end: 1.5 }]);
    expect(next.tracks[1]).toMatchObject({ start: 2, end: 4 });
    expect(next.tracks[2]).not.toHaveProperty("start");
  });
});

describe("snapCenter och toPixels", () => {
  it("fäster vid mitten och räknar om till pixlar", () => {
    expect(snapCenter(0.51)).toEqual({ value: 0.5, snapped: true });
    expect(snapCenter(0.6).snapped).toBe(false);
    expect(toPixels([0.5, 0.25, 0.25, 0.5], 1920, 1080)).toEqual([960, 270, 480, 540]);
  });
});
