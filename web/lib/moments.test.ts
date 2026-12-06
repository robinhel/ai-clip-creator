import { describe, expect, it } from "vitest";
import {
  clippable,
  hitsFirst,
  hms,
  listsMoments,
  mergeHits,
  momentsIntro,
  parseTime,
  queryProblem,
  shownMoments,
  signalColor,
  signalLabel,
  signalsIn,
  span,
} from "./moments";
import type { Moment } from "./types";

const base: Moment = {
  id: 1,
  run_id: 7,
  vod_id: "123",
  start_s: 0,
  end_s: 30,
  score: 50,
  signals: {},
  subscores: null,
  title: "",
  reason: "",
  quote: "",
  source: "auto",
  status: "ny",
  clip_id: null,
  clip_status: null,
  problem: null,
  has_video: true,
  why: [],
};
const m = (over: Partial<Moment>): Moment => ({ ...base, ...over });

const list = [
  m({ id: 1, start_s: 300, score: 60, signals: { chat_density: 0.6, audio_energy: 0.4 } }),
  m({ id: 2, start_s: 100, score: 90, signals: { existing_clip: 1 } }),
  m({ id: 3, start_s: 200, score: 70, signals: { chat_density: 1 }, status: "avfardad" }),
  m({ id: 4, start_s: 50, score: 90, signals: {} }),
];
const ids = (ms: Moment[]) => ms.map((x) => x.id);

describe("shownMoments", () => {
  it("sorts by time and hides dismissed", () => {
    expect(ids(shownMoments(list, { sort: "time", signal: null, dismissed: false }))).toEqual([4, 2, 1]);
  });
  it("sorts by score, highest first, then by time", () => {
    expect(ids(shownMoments(list, { sort: "score", signal: null, dismissed: false }))).toEqual([4, 2, 1]);
    expect(ids(shownMoments(list, { sort: "score", signal: null, dismissed: true }))).toEqual([4, 2, 3, 1]);
  });
  it("filters on a signal", () => {
    expect(ids(shownMoments(list, { sort: "time", signal: "chat_density", dismissed: true }))).toEqual([3, 1]);
  });
  it("does not change the list it gets", () => {
    shownMoments(list, { sort: "score", signal: null, dismissed: true });
    expect(ids(list)).toEqual([1, 2, 3, 4]);
  });
});

describe("signalsIn", () => {
  it("lists each signal once, most common first", () => {
    expect(signalsIn(list)).toEqual(["chat_density", "audio_energy", "existing_clip"]);
  });
});

describe("clippable", () => {
  it("keeps only checked moments that are new", () => {
    const all = [...list, m({ id: 5, status: "vald" }), m({ id: 6, status: "klippt" })];
    expect(clippable(all, new Set([1, 3, 5, 6, 99]))).toEqual([1]);
  });
});

describe("time", () => {
  it("writes h:mm:ss", () => {
    expect(hms(0)).toBe("0:00:00");
    expect(hms(3725.6)).toBe("1:02:05");
  });
  it("writes the span and the length", () => {
    expect(span(m({ start_s: 3600, end_s: 3645 }))).toBe("1:00:00–1:00:45 (45 s)");
  });
});

describe("signalLabel", () => {
  it("names known signals and keeps unknown ones", () => {
    expect(signalLabel("chat_density")).toBe("chat peak");
    expect(signalLabel("something_new")).toBe("something_new");
  });
});

describe("listsMoments", () => {
  it("is true for the modes that stop at the moments", () => {
    expect(listsMoments("ogonblick")).toBe(true);
    expect(listsMoments("sok")).toBe(true);
    expect(listsMoments("klipp")).toBe(false);
    expect(listsMoments(undefined)).toBe(false);
  });
});

describe("queryProblem", () => {
  it("needs a query of 1-200 characters", () => {
    expect(queryProblem("")).toMatch(/what to search for/);
    expect(queryProblem("   ")).toMatch(/what to search for/);
    expect(queryProblem("rage")).toBeNull();
    expect(queryProblem("x".repeat(200))).toBeNull();
    expect(queryProblem("x".repeat(201))).toMatch(/200/);
  });
});

describe("mergeHits", () => {
  it("adds new hits and updates the ones already in the list, without duplicates", () => {
    const hits = [m({ id: 9, start_s: 400, source: "sok" }), m({ id: 2, start_s: 100, score: 95 })];
    const merged = mergeHits(list, hits);
    expect(ids(merged).sort()).toEqual([1, 2, 3, 4, 9]);
    expect(merged.find((x) => x.id === 2)?.score).toBe(95);
  });
});

describe("hitsFirst", () => {
  it("puts the hits on top in ranked order and keeps the rest in their order", () => {
    const shown = shownMoments(list, { sort: "time", signal: null, dismissed: false });
    expect(ids(hitsFirst(shown, [1, 2]))).toEqual([1, 2, 4]);
  });
  it("skips hits that the filter hides", () => {
    const shown = shownMoments(list, { sort: "time", signal: null, dismissed: false });
    expect(ids(hitsFirst(shown, [3, 1]))).toEqual([1, 4, 2]);
  });
});

describe("momentsIntro", () => {
  it("fits the search mode", () => {
    expect(momentsIntro("sok")).toMatch(/^Moments that match your search\./);
    expect(momentsIntro("ogonblick")).toMatch(/^Claude picked these moments\./);
  });
});

describe("search signal", () => {
  it("has a label and a color of its own", () => {
    expect(signalLabel("search")).toBe("search match");
    expect(signalColor("search")).not.toBe("#a3a3a3");
  });
});

describe("parseTime", () => {
  it("reads m:ss, h:mm:ss and plain seconds", () => {
    expect(parseTime("1:05")).toBe(65);
    expect(parseTime("1:02:03")).toBe(3723);
    expect(parseTime("90")).toBe(90);
    expect(parseTime(" 0:30 ")).toBe(30);
  });
  it("gives null for empty and junk", () => {
    for (const bad of ["", "  ", "abc", "1:", ":30", "1:60", "1:2:3:4", "-5", "1.5:00"]) expect(parseTime(bad)).toBeNull();
  });
});
