import { describe, expect, it } from "vitest";
import { oneByOne, scheduleResults, submitLinks, summary, toggle, visibleSelection } from "./bulk";
import type { CampaignClip, ClipPost } from "./types";

describe("urvalet", () => {
  it("toggle lägger till och tar bort ett klipp", () => {
    expect(toggle([], 4)).toEqual([4]);
    expect(toggle([4, 7], 4)).toEqual([7]);
  });

  it("visibleSelection behåller bara klipp som syns", () => {
    expect(visibleSelection([4, 7, 9], [7, 9, 11])).toEqual([7, 9]);
  });
});

describe("summary", () => {
  it("räknar lyckade och misslyckade med skälen", () => {
    const text = summary(
      [
        { id: 1, ok: true },
        { id: 2, ok: true },
        { id: 3, ok: true },
        { id: 4, ok: false, error: "The rule check found problems." },
      ],
      "approved"
    );
    expect(text).toBe("3 approved, 1 failed: The rule check found problems.");
  });

  it("säger samma skäl en gång", () => {
    const text = summary(
      [
        { id: 1, ok: false, error: "No slot" },
        { id: 2, ok: false, error: "No slot" },
      ],
      "scheduled"
    );
    expect(text).toBe("0 scheduled, 2 failed: No slot");
  });

  it("utan fel bara antalet", () => {
    expect(summary([{ id: 1, ok: true }], "rejected")).toBe("1 rejected");
  });
});

describe("oneByOne", () => {
  it("kör anropen ett i taget i ordning", async () => {
    const log: string[] = [];
    let running = 0;
    const results = await oneByOne([1, 2, 3], async (id) => {
      running++;
      expect(running).toBe(1);
      log.push(`start ${id}`);
      await new Promise((r) => setTimeout(r, 1));
      log.push(`end ${id}`);
      running--;
    });
    expect(log).toEqual(["start 1", "end 1", "start 2", "end 2", "start 3", "end 3"]);
    expect(results).toEqual([
      { id: 1, ok: true },
      { id: 2, ok: true },
      { id: 3, ok: true },
    ]);
  });

  it("ett fel stoppar inte resten och felets text sparas", async () => {
    const results = await oneByOne([1, 2, 3], async (id) => {
      if (id === 2) throw new Error("The clip is already posted.");
    });
    expect(results).toEqual([
      { id: 1, ok: true },
      { id: 2, ok: false, error: "The clip is already posted." },
      { id: 3, ok: true },
    ]);
  });
});

describe("scheduleResults", () => {
  it("ger ett resultat per valt klipp", () => {
    const at = "2026-12-06T11:00:00+01:00";
    const res = {
      scheduled: [
        { clip_id: 1, pack_id: 1, platform: "youtube", account: "a", at, post_id: 10 },
        { clip_id: 1, pack_id: 1, platform: "tiktok", account: "b", at, post_id: 11 },
      ],
      skipped: [{ clip_id: 2, reason: "No free slot in 14 days." }],
    };
    expect(scheduleResults([1, 2, 3], res)).toEqual([
      { id: 1, ok: true, note: "youtube 6 Dec, 11:00, tiktok 6 Dec, 11:00" },
      { id: 2, ok: false, error: "No free slot in 14 days." },
      { id: 3, ok: false, error: "The server did not schedule the clip." },
    ]);
  });
});

describe("submitLinks", () => {
  const post = (url: string, status: ClipPost["status"]) => ({ url, status }) as ClipPost;
  it("tar inläggens länkar som väntar, annars klippets länk", () => {
    const clips = [
      { url: null, posts: [post("https://yt/1", "postad"), post("https://tt/1", "inskickad")] },
      { url: "https://tt/2", posts: [] },
      { url: null, posts: [] },
    ] as unknown as CampaignClip[];
    expect(submitLinks(clips)).toBe("https://yt/1\nhttps://tt/2");
  });
});
