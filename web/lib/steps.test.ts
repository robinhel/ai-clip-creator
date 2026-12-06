import { describe, expect, it } from "vitest";
import { byNewest, byScore, bySubmitTime, defaultStep, isStep, SORTS, sortClips, fixHint, rejectedFix, stepCount, stepOf, stepOrder, submitDeadline } from "./steps";
import type { CampaignClip, ClipPost } from "./types";

const MIN = 60_000;
const NOW = Date.parse("2026-11-17T18:00:00Z");
const post = (status: ClipPost["status"], minutesAgo: number): ClipPost =>
  ({ status, created: new Date(NOW - minutesAgo * MIN).toISOString() }) as ClipPost;
const clip = (posts: ClipPost[]): CampaignClip => ({ status: "postad", posts }) as CampaignClip;

describe("stegen i Klippen", () => {
  it("underkända klipp hör till Att granska, nekade och inskickade till ingen flik", () => {
    expect(stepOf("underkand")).toBe("granska");
    expect(stepOf("godkand")).toBe("posta");
    expect(stepOf("postad")).toBe("skicka-in");
    expect(stepOf("nekad")).toBeNull();
    expect(stepOf("inskickad")).toBeNull();
    expect(stepOf("redigeras")).toBe("redigera");
    expect(stepCount({ renderad: 2, underkand: 1, godkand: 5 }, "granska")).toBe(3);
  });

  it("Skicka in kommer först och öppnas utan ?tab när något väntar", () => {
    expect(stepOrder({ renderad: 4, postad: 1 })).toEqual(["redigera", "skicka-in", "granska", "posta"]);
    expect(defaultStep({ renderad: 4, postad: 1 })).toBe("skicka-in");
  });

  it("utan något att skicka in står Skicka in sist, och första fliken med klipp öppnas", () => {
    expect(stepOrder({ godkand: 2 })).toEqual(["redigera", "granska", "posta", "skicka-in"]);
    expect(defaultStep({ godkand: 2, nekad: 9 })).toBe("posta");
    expect(defaultStep({})).toBe("granska");
  });

  it("tar emot ordningen utan Skicka in, som i General", () => {
    expect(defaultStep({ postad: 1, godkand: 1 }, ["granska", "posta"])).toBe("posta");
    expect(defaultStep({ postad: 1 }, ["granska", "posta"])).toBe("granska");
  });

  it("Editing står först men öppnas bara med ?tab=redigera: utan ?tab öppnas samma flik som förut", () => {
    expect(isStep("redigera")).toBe(true);
    expect(stepCount({ redigeras: 2, renderad: 1 }, "redigera")).toBe(2);
    expect(defaultStep({ redigeras: 2, renderad: 1 })).toBe("granska");
    expect(defaultStep({ redigeras: 2 })).toBe("granska");
    expect(defaultStep({ redigeras: 2, godkand: 1 })).toBe("posta");
  });
});

describe("submitDeadline", () => {
  it("tar den närmaste tiden bland inlägg som inte är inskickade", () => {
    const clips = [clip([post("postad", 5), post("inskickad", 25)]), clip([post("postad", 20)])];
    // 20 minuter sedan + 30 minuter: 10 minuter kvar.
    expect(submitDeadline(clips, NOW)).toBe(NOW + 10 * MIN);
  });

  it("hoppar över tider som har gått ut, och svarar null när inget väntar", () => {
    expect(submitDeadline([clip([post("postad", 45), post("postad", 2)])], NOW)).toBe(NOW + 28 * MIN);
    expect(submitDeadline([clip([post("postad", 31)])], NOW)).toBeNull();
    expect(submitDeadline([clip([post("inskickad", 1)])], NOW)).toBeNull();
  });

  it("Skicka in visar först klippen som hinner skickas in, minst tid kvar överst, och sist de där tiden har gått ut", () => {
    const late = { ...clip([post("postad", 40)]), id: 1 };
    const twentyLeft = { ...clip([post("postad", 10)]), id: 2 };
    const fiveLeft = { ...clip([post("postad", 25)]), id: 3 };
    // Ett gammalt inlägg har gått ut, men ett nytt på en annan plattform hinner: det nya räknas.
    const newPost = { ...clip([post("postad", 35), post("postad", 2)]), id: 4 };
    const order = [late, twentyLeft, fiveLeft, newPost].sort(bySubmitTime(NOW)).map((c) => c.id);
    expect(order).toEqual([3, 2, 4, 1]);
  });

  describe("rejectedFix: hur Robin rättar ett underkänt klipp", () => {
    const failed = (vod_id: string, problems: string[]) => ({ status: "underkand", vod_id, problems }) as CampaignClip;
    const caption = "Caption is missing the hashtag #ad.";
    const sound = "The clip has no sound. The stream's sound must be heard.";
    // Texterna från rules.py. De gamla är svenska, från klipp i klipp.db, med punkt eller komma i talet.
    const short = "The clip is 7.9 s. The campaign requires at least 11 s.";
    const shortOld = "Klippet är 4.0 s. Kampanjen kräver minst 7 s.";
    const long = "The clip is 72.4 s. The campaign allows at most 60 s.";
    const longOld = "Klippet är 61.2 s. Profilens tak är 59.5 s.";

    it("fel bara i captionen rättas med captionen, också för en egen video", () => {
      expect(rejectedFix(failed("v123", [caption]))).toEqual({ kind: "caption" });
      expect(rejectedFix(failed("upload", [caption]))).toEqual({ kind: "caption" });
    });

    it("ett för kort klipp ur ett projekt kan inte bli längre: inte projektsidan, också med fel i captionen", () => {
      expect(rejectedFix(failed("Skyborne_WalkOnAir", [short]))).toEqual({ kind: "kort" });
      expect(rejectedFix(failed("v123", [shortOld]))).toEqual({ kind: "kort" });
      expect(rejectedFix(failed("v123", [caption, short]))).toEqual({ kind: "kort" });
    });

    it("ett för långt klipp kortas med Redigera till profilens tak, med komma i talet", () => {
      expect(rejectedFix(failed("v123", [long]))).toEqual({ kind: "lang", max: "60", caption: false });
      expect(rejectedFix(failed("v123", [longOld]))).toEqual({ kind: "lang", max: "59.5", caption: false });
      expect(rejectedFix(failed("v123", [long, caption]))).toEqual({ kind: "lang", max: "60", caption: true });
      // Redigera finns också för en egen video.
      expect(rejectedFix(failed("upload", [long]))).toEqual({ kind: "lang", max: "60", caption: false });
    });

    it("texten för ett för långt klipp har kampanjens tak ur felet, inte ett fast tal", () => {
      const hint = (problems: string[]) => fixHint(rejectedFix(failed("v123", problems))!);
      // blizzard_nordics har max_seconds 45, skiimasktimmy 60.
      expect(hint(["Klippet är 50,0 s. Profilens tak är 45 s."])).toContain("at most 45 s.");
      expect(hint(["Klippet är 61.0 s. Profilens tak är 59.5 s."])).toContain("at most 59.5 s.");
      expect(hint(["Klippet är 50,0 s. Profilens tak är 45 s."])).not.toContain("60");
    });

    it("längd och ett annat fel: gör klippen kampanjklara igen på projektsidan, som förut", () => {
      expect(rejectedFix(failed("v123", [short, sound]))).toEqual({ kind: "projekt" });
      expect(rejectedFix(failed("v123", [long, sound]))).toEqual({ kind: "projekt" });
      expect(rejectedFix(failed("v123", [caption, sound]))).toEqual({ kind: "projekt" });
    });

    it("ingen rad för ett klipp som inte är underkänt, eller en egen video som är för kort", () => {
      // Servern lägger själv till "Upload a longer video or press No." på en egen video.
      expect(rejectedFix(failed("upload", [`${short} Upload a longer video or press No.`]))).toBeNull();
      expect(rejectedFix(failed("upload", [sound]))).toBeNull();
      expect(rejectedFix({ status: "renderad", vod_id: "v123", problems: [] } as unknown as CampaignClip)).toBeNull();
    });
  });
});

describe("byScore i Att granska och Att posta", () => {
  const scored = (id: number, score: number | null) => ({ id, score, status: "godkand" }) as CampaignClip;

  it("högst poäng först, klipp utan poäng sist, lika poäng nyast först", () => {
    const clips = [scored(6, 0), scored(7, 64), scored(8, 91), scored(9, 52), scored(10, null), scored(11, 64)];
    expect(clips.sort(byScore).map((c) => c.id)).toEqual([8, 11, 7, 9, 6, 10]);
  });
});

describe("sortering i klipplistorna", () => {
  const made = (id: number, created: string, score: number | null = null, updated = created) =>
    ({ id, created, updated, score, status: "renderad" }) as CampaignClip;

  it("Newest lägger klippet med senast created överst, lika tid: högre id först", () => {
    const clips = [made(1, "2026-11-30T10:00:00+00:00"), made(2, "2026-12-01T09:00:00+00:00"), made(3, "2026-11-30T10:00:00+00:00")];
    expect(clips.sort(byNewest).map((c) => c.id)).toEqual([2, 3, 1]);
  });

  it("första valet i varje lista är dagens ordning", () => {
    expect(SORTS.granska[0]).toBe("score");
    expect(SORTS.posta[0]).toBe("score");
    expect(SORTS.nekad[0]).toBe("rejected");
    expect(SORTS["skicka-in"][0]).toBe("deadline");
  });

  it("Recently rejected: lika updated ger högre id först", () => {
    const clips = [made(1, "2026-11-30T10:00:00+00:00"), made(2, "2026-11-30T10:00:00+00:00")];
    expect(sortClips(clips, "rejected").map((c) => c.id)).toEqual([2, 1]);
  });

  it("sortClips sorterar efter valet utan att ändra listan den får", () => {
    const clips = [
      made(1, "2026-11-29T10:00:00+00:00", 90, "2026-11-30T12:00:00+00:00"),
      made(2, "2026-12-01T10:00:00+00:00", null, "2026-12-01T10:00:00+00:00"),
      made(3, "2026-11-30T10:00:00+00:00", 50, "2026-12-01T11:00:00+00:00"),
    ];
    expect(sortClips(clips, "newest").map((c) => c.id)).toEqual([2, 3, 1]);
    expect(sortClips(clips, "score").map((c) => c.id)).toEqual([1, 3, 2]);
    expect(sortClips(clips, "rejected").map((c) => c.id)).toEqual([3, 2, 1]);
    expect(clips.map((c) => c.id)).toEqual([1, 2, 3]);
  });

  it("sortClips med deadline: minst tid kvar först", () => {
    const withPost = (id: number, minutesAgo: number) => ({ ...clip([post("postad", minutesAgo)]), id });
    const clips = [withPost(1, 5), withPost(2, 25), withPost(3, 40)];
    expect(sortClips(clips, "deadline", NOW).map((c) => c.id)).toEqual([2, 1, 3]);
  });
});
