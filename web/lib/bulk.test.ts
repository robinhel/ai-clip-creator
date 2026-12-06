import { describe, expect, it } from "vitest";
import { oneByOne, scheduleQuestion, scheduleResults, submitLinks, submitStep, summary, toggle, visibleSelection } from "./bulk";
import type { ScheduleResult } from "./todayApi";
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
    const res: ScheduleResult = {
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

  it("visar hoppade poster för ett klipp som annars lyckades", () => {
    const at = "2026-12-06T11:00:00+01:00";
    const res: ScheduleResult = {
      scheduled: [{ clip_id: 1, pack_id: 1, platform: "youtube", account: "a", at, post_id: 10 }],
      skipped: [{ clip_id: 1, reason: "Instagram is warming up." }],
    };
    expect(scheduleResults([1], res)).toEqual([{ id: 1, ok: true, note: "youtube 6 Dec, 11:00; skipped: Instagram is warming up." }]);
  });
});

describe("scheduleQuestion", () => {
  it("nämner inte plattformar som paketet kanske saknar", () => {
    expect(scheduleQuestion(3)).toBe(
      "Schedule 3 clips in the channel packs? YouTube first, then TikTok and Instagram where the pack has them. TikTok becomes a reminder.",
    );
    expect(scheduleQuestion(1)).toMatch(/^Schedule 1 clip in the channel packs\?/);
  });
});

describe("submitStep", () => {
  const post = (id: number, status: ClipPost["status"]) => ({ id, status }) as ClipPost;
  it("tar inläggen som väntar", () => {
    expect(submitStep({ posts: [post(1, "postad"), post(2, "inskickad")] } as CampaignClip)).toEqual({ posts: [1] });
  });
  it("tar klippet när servern inte har inlägg", () => {
    expect(submitStep({ posts: [] } as unknown as CampaignClip)).toEqual({ clip: true });
  });
  it("hoppar över ett klipp utan inlägg som väntar, med skäl", () => {
    expect(submitStep({ posts: [post(2, "inskickad")] } as CampaignClip)).toEqual({ skip: "No post waits to be submitted." });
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

describe("isContentRewardsUrl (guiden)", () => {
  it("godtar bara länkar till contentrewards.com", async () => {
    const { isContentRewardsUrl } = await import("./guideApi");
    expect(isContentRewardsUrl("https://contentrewards.com/c/campaigns/1")).toBe(true);
    expect(isContentRewardsUrl("https://www.contentrewards.com/x")).toBe(true);
    expect(isContentRewardsUrl("https://whop.com/joined/x")).toBe(false);
    expect(isContentRewardsUrl("https://evilcontentrewards.com/x")).toBe(false);
    expect(isContentRewardsUrl("not a link")).toBe(false);
  });
});
