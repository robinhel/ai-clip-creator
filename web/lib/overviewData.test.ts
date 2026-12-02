import { describe, expect, it } from "vitest";
import { costRows, latestChanges, showValue, topClips, weekYes } from "./overviewData";
import type { CampaignLearning, ProfileChange } from "./types";

type View = CampaignLearning["views"][number];

function view(over: Partial<View> = {}): View {
  return { clip_id: 1, title: "Kul", platform: "tiktok", url: "https://www.tiktok.com/@me/video/1", views: 10, likes: 1, created: "2026-11-20T10:00:00Z", ...over };
}

function change(over: Partial<ProfileChange> = {}): ProfileChange {
  return { id: 1, key: "clip_max_s", old_value: 45, new_value: 32, why: "Shorter clips", at: "2026-11-29T09:12:00Z", undone_at: null, status: "active", ...over };
}

describe("topClips", () => {
  it("gives the three clips with the most views, most first", () => {
    const rows = [
      view({ clip_id: 1, views: 100 }),
      view({ clip_id: 2, views: 900 }),
      view({ clip_id: 3, views: 500 }),
      view({ clip_id: 4, views: 50 }),
    ];
    expect(topClips(rows).map((r) => r.clip_id)).toEqual([2, 3, 1]);
  });

  it("skips posts without views", () => {
    expect(topClips([view({ views: null }), view({ clip_id: 2, views: 0 })]).map((r) => r.clip_id)).toEqual([2]);
  });

  it("shows a clip once, with its post that has the most views", () => {
    const rows = [
      view({ clip_id: 1, views: 300, platform: "tiktok" }),
      view({ clip_id: 1, views: 800, platform: "youtube_shorts" }),
      view({ clip_id: 2, views: 200 }),
    ];
    const top = topClips(rows);
    expect(top.map((r) => [r.clip_id, r.views])).toEqual([
      [1, 800],
      [2, 200],
    ]);
    expect(top[0].platform).toBe("youtube_shorts");
  });
});

describe("latestChanges", () => {
  it("gives the three newest changes, newest first", () => {
    const list = [
      change({ id: 1, at: "2026-11-01T00:00:00Z" }),
      change({ id: 2, at: "2026-11-29T00:00:00Z" }),
      change({ id: 3, at: "2026-11-10T00:00:00Z" }),
      change({ id: 4, at: "2026-11-20T00:00:00Z" }),
    ];
    expect(latestChanges(list).map((c) => c.id)).toEqual([2, 4, 3]);
  });

  it("gives an empty list when there are no changes", () => {
    expect(latestChanges([])).toEqual([]);
  });
});

describe("showValue", () => {
  it("writes lists, empty values and objects so a person can read them", () => {
    expect(showValue(["#a", "#b"])).toBe("#a, #b");
    expect(showValue(null)).toBe("none");
    expect(showValue(32)).toBe("32");
    expect(showValue("x")).toBe("x");
    expect(showValue({ a: 1 })).toBe('{"a":1}');
  });
});

describe("weekYes", () => {
  const week = (yes_pct: number | null) => ({ week: "2026-11-30", yes: 1, no: 1, yes_pct });

  it("gives this week's yes share and the change from last week", () => {
    expect(weekYes([week(66), week(72)])).toEqual({ pct: 72, diff: 6 });
  });

  it("rounds to whole percent", () => {
    expect(weekYes([week(100 / 3), week(200 / 3)])).toEqual({ pct: 67, diff: 34 });
  });

  it("has no change without last week's share", () => {
    expect(weekYes([week(null), week(72)])).toEqual({ pct: 72, diff: null });
  });

  it("gives null without answers this week", () => {
    expect(weekYes([week(50), week(null)])).toBeNull();
    expect(weekYes([])).toBeNull();
  });
});

describe("costRows", () => {
  it("sorts the purposes by cost, with a label and a share of the total", () => {
    const { rows, calls, usd } = costRows({
      transkribering: { calls: 41, usd: 1 },
      valja: { calls: 28, usd: 3 },
    });
    expect(rows.map((r) => [r.purpose, r.label, r.share])).toEqual([
      ["valja", "Picking clips", 75],
      ["transkribering", "Transcription", 25],
    ]);
    expect(calls).toBe(69);
    expect(usd).toBe(4);
  });

  it("shows an unknown purpose with its own name", () => {
    expect(costRows({ "viral-analys": { calls: 2, usd: 0.5 } }).rows[0].label).toBe("viral-analys");
  });

  it("gives share 0 when nothing cost money", () => {
    const { rows, usd } = costRows({ apify: { calls: 1, usd: 0 } });
    expect(rows[0].share).toBe(0);
    expect(usd).toBe(0);
  });
});
