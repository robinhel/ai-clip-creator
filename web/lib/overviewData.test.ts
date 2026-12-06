import { describe, expect, it } from "vitest";
import { costRows, latestChanges } from "./overviewData";
import type { ProfileChange } from "./types";

function change(over: Partial<ProfileChange> = {}): ProfileChange {
  return { id: 1, key: "clip_max_s", old_value: 45, new_value: 32, why: "Shorter clips", at: "2026-11-29T09:12:00Z", undone_at: null, status: "active", ...over };
}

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
    expect(costRows({ "made-up-purpose": { calls: 2, usd: 0.5 } }).rows[0].label).toBe("made-up-purpose");
  });

  it("has an English label for every purpose the app logs", () => {
    const purposes = ["efterlikna", "förebild", "repliker", "variant_cut", "version_hook", "viralpoang", "apify", "apify general", "apify views", "viral-analys", "hook-stil", "valja+bilder"];
    const rows = costRows(Object.fromEntries(purposes.map((p) => [p, { calls: 1, usd: 1 }]))).rows;
    for (const row of rows) expect(row.label, row.purpose).not.toBe(row.purpose);
    expect(new Set(rows.map((r) => r.label)).size).toBe(rows.length);
  });

  it("gives share 0 when nothing cost money", () => {
    const { rows, usd } = costRows({ apify: { calls: 1, usd: 0 } });
    expect(rows[0].share).toBe(0);
    expect(usd).toBe(0);
  });
});
