import { describe, expect, it } from "vitest";
import { goingNumbers, mondayOf, topClips, viewsPerWeek } from "../components/learning/numbers";
import type { CampaignLearning } from "./types";

type Post = CampaignLearning["views"][number];
const post = (clip_id: number, views: number | null, created: string | null, extra: Partial<Post> = {}): Post => ({
  clip_id,
  title: `Clip ${clip_id}`,
  platform: "tiktok",
  url: `https://x/${clip_id}/${created}`,
  views,
  likes: null,
  created,
  ...extra,
});

describe("mondayOf", () => {
  it("ger veckans måndag som YYYY-MM-DD", () => {
    expect(mondayOf("2026-11-26T12:00:00")).toBe("2026-11-23"); // torsdag
    expect(mondayOf("2026-11-23T12:00:00")).toBe("2026-11-23"); // måndag
    expect(mondayOf("2026-11-29T12:00:00")).toBe("2026-11-23"); // söndag
  });
});

describe("topClips", () => {
  it("summerar ett klipps inlägg och tar de tre med flest visningar", () => {
    const top = topClips([
      post(1, 100, "2026-11-20T12:00:00"),
      post(2, 5000, "2026-11-21T12:00:00", { likes: 40 }),
      post(2, 1000, "2026-11-22T12:00:00", { platform: "youtube_shorts", likes: 2 }),
      post(3, 3000, "2026-11-23T12:00:00"),
      post(4, 2000, "2026-11-24T12:00:00"),
      post(5, null, "2026-11-25T12:00:00"),
    ]);
    expect(top.map((c) => [c.clip_id, c.views])).toEqual([
      [2, 6000],
      [3, 3000],
      [4, 2000],
    ]);
    expect(top[0].likes).toBe(42);
    expect(top[0].url).toBe("https://x/2/2026-11-21T12:00:00"); // inlägget med flest visningar
    expect(top[0].platforms).toEqual(["tiktok", "youtube_shorts"]);
  });

  it("tar inte med klipp utan visningar", () => {
    expect(topClips([post(1, null, null), post(2, 0, null)])).toEqual([]);
  });
});

describe("viewsPerWeek", () => {
  it("summerar visningarna per vecka inläggen kom ut, och 0 för veckor utan", () => {
    const weeks = ["2026-11-16", "2026-11-23"];
    const sums = viewsPerWeek(
      [post(1, 100, "2026-11-17T12:00:00"), post(2, 50, "2026-11-19T12:00:00"), post(3, 7, "2026-11-01T12:00:00"), post(4, null, "2026-11-24T12:00:00")],
      weeks,
    );
    expect(sums).toEqual([
      { week: "2026-11-16", views: 150 },
      { week: "2026-11-23", views: 0 },
    ]);
  });
});

describe("goingNumbers", () => {
  it("räknar ja denna vecka, ändringen mot förra veckan, postade klipp, visningar och klipp över 2 000", () => {
    const n = goingNumbers({
      yes_rate_weeks: [
        { week: "2026-11-16", yes: 2, no: 2, yes_pct: 50 },
        { week: "2026-11-23", yes: 3, no: 1, yes_pct: 75 },
      ],
      views: [post(1, 1500, null), post(1, 600, null), post(2, 300, null), post(3, null, null)],
    });
    expect(n).toEqual({ yesPct: 75, yesDiff: 25, posted: 3, views: 2400, reached: 1, withViews: 2 });
  });

  it("ger null när veckorna saknar svar", () => {
    const n = goingNumbers({ yes_rate_weeks: [{ week: "2026-11-23", yes: 0, no: 0, yes_pct: null }], views: [] });
    expect(n).toEqual({ yesPct: null, yesDiff: null, posted: 0, views: 0, reached: 0, withViews: 0 });
  });
});
