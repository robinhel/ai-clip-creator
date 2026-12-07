import { describe, expect, it } from "vitest";
import { canLater, lockReason, manyText, notDone, pickPlatforms, runEach, sendable, toggle, uploadRunning } from "./publishMany";

describe("pickPlatforms", () => {
  const open = ["tiktok", "youtube_shorts"] as const;

  it("preset går före sparade val", () => {
    expect(pickPlatforms([...open], null, "youtube_shorts", ["tiktok"])).toEqual(["youtube_shorts"]);
  });

  it("utan preset gäller de sparade valen, bara de som är öppna", () => {
    expect(pickPlatforms([...open], null, undefined, ["instagram_reels", "youtube_shorts", "tiktok"])).toEqual(["tiktok", "youtube_shorts"]);
  });

  it("inget sparat eller inget öppet av det sparade ger den första öppna", () => {
    expect(pickPlatforms([...open], null, undefined, undefined)).toEqual(["tiktok"]);
    expect(pickPlatforms([...open], null, undefined, ["instagram_reels"])).toEqual(["tiktok"]);
  });

  it("Robins egna val gäller, också en tom lista", () => {
    expect(pickPlatforms([...open], ["youtube_shorts"], "tiktok", ["tiktok"])).toEqual(["youtube_shorts"]);
    expect(pickPlatforms([...open], [], "tiktok", ["tiktok"])).toEqual([]);
  });

  it("förvalet hoppar över plattformar som inte kan skickas nu, som en schemalagd eller en uppladdning som väntar", () => {
    const all = ["tiktok", "youtube_shorts", "instagram_reels"] as const;
    expect(pickPlatforms([...all], null, undefined, [...all], ["tiktok", "youtube_shorts"])).toEqual(["instagram_reels"]);
    // Allt sparat hoppas över: den första öppna som går.
    expect(pickPlatforms([...all], null, undefined, ["tiktok"], ["tiktok"])).toEqual(["youtube_shorts"]);
  });

  it("går ingen att skicka blir den första öppna kvar, så att delen visar varför", () => {
    expect(pickPlatforms([...open], null, undefined, ["tiktok"], [...open])).toEqual(["tiktok"]);
  });
});

describe("toggle", () => {
  it("kryssar i i plattformarnas ordning och kryssar ur", () => {
    expect(toggle(["instagram_reels"], "tiktok", true)).toEqual(["tiktok", "instagram_reels"]);
    expect(toggle(["tiktok", "instagram_reels"], "tiktok", false)).toEqual(["instagram_reels"]);
  });
});

describe("canLater", () => {
  it("uppladdning kan bli Senare på alla tre, posta själv bara på TikTok som påminnelse", () => {
    expect(canLater("tiktok", "direkt")).toBe(true);
    expect(canLater("youtube_shorts", "direkt")).toBe(true);
    expect(canLater("instagram_reels", "direkt")).toBe(true);
    expect(canLater("tiktok", "sjalv")).toBe(true);
    expect(canLater("youtube_shorts", "sjalv")).toBe(false);
    expect(canLater("instagram_reels", "sjalv")).toBe(false);
    expect(canLater("tiktok", "utkast")).toBe(false);
  });
});

describe("sendable", () => {
  it("en plattform skickas alltid med knappen, också posta själv", () => {
    expect(sendable(["youtube_shorts"], { youtube_shorts: "sjalv" }, "nu")).toEqual(["youtube_shorts"]);
  });

  it("med flera skickar knappen inte posta själv Nu, men en påminnelse Senare", () => {
    const ways = { tiktok: "sjalv", youtube_shorts: "direkt", instagram_reels: "sjalv" } as const;
    expect(sendable(["tiktok", "youtube_shorts", "instagram_reels"], ways, "nu")).toEqual(["youtube_shorts"]);
    expect(sendable(["tiktok", "youtube_shorts"], ways, "senare")).toEqual(["tiktok", "youtube_shorts"]);
  });
});

describe("manyText", () => {
  it("säger vart det går", () => {
    expect(manyText(["tiktok", "youtube_shorts"], "nu")).toBe("Post to TikTok + YouTube");
    expect(manyText(["tiktok", "youtube_shorts", "instagram_reels"], "senare")).toBe("Schedule on TikTok + YouTube + Instagram");
  });

  it("utan plattform att skicka, när alla är posta själv, pekar texten på delarnas egna knappar", () => {
    expect(manyText([], "nu")).toBe("Post yourself above");
  });
});

describe("lockReason", () => {
  it("låst utan plattform", () => {
    expect(lockReason({ open: 0, selected: 0, sendable: 0, common: null, parts: [] })).toBe("The clip is already on all the campaign's platforms.");
    expect(lockReason({ open: 2, selected: 0, sendable: 0, common: null, parts: [] })).toBe("Choose at least one platform.");
  });

  it("låst när bara posta själv är valt på flera", () => {
    expect(lockReason({ open: 2, selected: 2, sendable: 0, common: null, parts: [] })).toMatch(/own button/);
  });

  it("en del som inte är grön låser knappen och säger vilken plattform", () => {
    const parts = [
      { platform: "tiktok" as const, reason: null },
      { platform: "youtube_shorts" as const, reason: "Write a title." },
    ];
    expect(lockReason({ open: 2, selected: 2, sendable: 2, common: null, parts })).toBe("YouTube: Write a title.");
  });

  it("med en plattform står skälet utan namn, som förut", () => {
    expect(lockReason({ open: 2, selected: 1, sendable: 1, common: null, parts: [{ platform: "tiktok", reason: "Choose." }] })).toBe("Choose.");
  });

  it("gemensamt skäl, som tiden, går först; alla gröna ger null", () => {
    const parts = [{ platform: "tiktok" as const, reason: "x" }];
    expect(lockReason({ open: 1, selected: 1, sendable: 1, common: "Choose a date and time.", parts })).toBe("Choose a date and time.");
    expect(lockReason({ open: 1, selected: 2, sendable: 2, common: null, parts: [{ platform: "tiktok", reason: null }] })).toBeNull();
  });
});

describe("runEach", () => {
  it("ett anrop per plattform, i tur och ordning; ett fel stoppar inte de andra", async () => {
    const calls: string[] = [];
    const results = await runEach(["tiktok", "youtube_shorts", "instagram_reels"], async (p) => {
      calls.push(p);
      if (p === "youtube_shorts") throw new Error("409 BUSY");
      return `ok ${p}`;
    });
    expect(calls).toEqual(["tiktok", "youtube_shorts", "instagram_reels"]);
    expect(results).toEqual({
      tiktok: { ok: true, value: "ok tiktok" },
      youtube_shorts: { ok: false, error: "409 BUSY" },
      instagram_reels: { ok: true, value: "ok instagram_reels" },
    });
  });

  it("det första anropet startar direkt i klicket, så att kopieringen av captionen tillåts", () => {
    let started = false;
    void runEach(["tiktok"], async () => {
      started = true;
      return 1;
    });
    expect(started).toBe(true);
  });

  it("ett fel utan text får en standardtext", async () => {
    const results = await runEach(["tiktok"], () => Promise.reject("nej"));
    expect(results.tiktok).toEqual({ ok: false, error: "That did not work. Try again." });
  });
});

describe("Try again", () => {
  it("skickar bara den som misslyckades, aldrig den som lyckades", async () => {
    const calls: string[] = [];
    let youtubeFails = true;
    const call = async (p: string) => {
      calls.push(p);
      if (p === "youtube_shorts" && youtubeFails) throw new Error("409 BUSY");
      return p;
    };
    const first = await runEach(["tiktok", "youtube_shorts"], call);
    youtubeFails = false;
    // Try again på raden, och också om hela listan skulle skickas igen.
    const again = { ...first, ...(await runEach(notDone(first, ["youtube_shorts"]), call)) };
    const all = { ...again, ...(await runEach(notDone(again, ["tiktok", "youtube_shorts"]), call)) };
    expect(calls).toEqual(["tiktok", "youtube_shorts", "youtube_shorts"]);
    expect(all.youtube_shorts).toEqual({ ok: true, value: "youtube_shorts" });
  });

  it("utan resultat skickas alla", () => {
    expect(notDone(null, ["tiktok", "instagram_reels"])).toEqual(["tiktok", "instagram_reels"]);
  });
});

describe("uploadRunning", () => {
  it("spärrar medan uppladdningen pågår, så att ett nytt försök inte ger dubbelpost", () => {
    // YouTube: uploading, uploaded (behandlas). TikTok direkt: processing och TikToks processing_upload. Instagram: processing.
    for (const s of ["uploading", "uploaded", "processing", "processing_upload", "processing_download"]) expect(uploadRunning(s)).toBe(true);
  });

  it("en avslutad uppladdning spärrar inte, även om inlägget aldrig länkas (privat YouTube-video)", () => {
    for (const s of ["processed", "published", "publish_complete", "failed", undefined]) expect(uploadRunning(s)).toBe(false);
  });
});
