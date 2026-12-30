import { describe, expect, it } from "vitest";
import { bandText, formatText, luckText, notFetched, scoreText, timesText, trendText, undoError } from "./checkText";

describe("scoreText", () => {
  it("svarar i en mening för varje läge", () => {
    expect(scoreText({ state: "too_few", n: 5, needed: 12 })).toBe("Too few clips to say. 5 of 12.");
    expect(scoreText({ state: "no_link", n: 14, needed: 12 })).toBe("Not so far. A higher score has not meant more views.");
    expect(scoreText({ state: "works", n: 14, needed: 12 })).toBe("Yes. Clips with a higher score got more views.");
    expect(scoreText({ state: "backwards", n: 14, needed: 12 })).toBe("No, the opposite. Clips with a higher score got fewer views.");
  });
});

describe("luckText", () => {
  it("visar hela procent och aldrig noll", () => {
    expect(luckText(0.03)).toBe("Risk that this is luck: 3%");
    expect(luckText(0.345)).toBe("Risk that this is luck: 35%");
    expect(luckText(0.0005)).toBe("Risk that this is luck: under 1%");
  });
});

describe("bandText", () => {
  it("skriver från och till, eller ett tal när gruppen har samma poäng", () => {
    expect(bandText({ score_min: 40, score_max: 52 })).toBe("Score 40 to 52");
    expect(bandText({ score_min: 52, score_max: 52 })).toBe("Score 52");
  });
});

describe("timesText", () => {
  it("har en decimal under tio och hela tal från tio", () => {
    expect(timesText(672.6)).toBe("673x");
    expect(timesText(2.14)).toBe("2.1x");
    expect(timesText(3)).toBe("3x");
    expect(timesText(1234.4)).toBe("1,234x");
  });
});

describe("trendText", () => {
  it("säger trenden i ord", () => {
    expect(trendText({ state: "tiring", ratio: 0.45 })).toBe("Slowing down. The 10 newest posts that are at least 7 days old get about half of what is normal.");
    expect(trendText({ state: "tiring", ratio: 0.3 })).toBe("Slowing down. The 10 newest posts that are at least 7 days old get about a third of what is normal.");
    expect(trendText({ state: "tiring", ratio: 0.1 })).toBe("Slowing down. The 10 newest posts that are at least 7 days old get less than a fifth of what is normal.");
    expect(trendText({ state: "steady", ratio: 0.75 })).toBe("Steady. The 10 newest posts that are at least 7 days old get about three quarters of what is normal.");
    expect(trendText({ state: "steady", ratio: 1.04 })).toBe("Steady. The 10 newest posts that are at least 7 days old get about what is normal.");
    expect(trendText({ state: "growing", ratio: 2.1 })).toBe("Growing. The 10 newest posts that are at least 7 days old get about 2.1x what is normal.");
  });
});

describe("formatText", () => {
  it("skriver klipplängden i sekunder", () => {
    expect(formatText({ feature: "length", value: "20-34", times: 2.1 })).toBe("Clips of 20-34 s get 2.1x normal");
    expect(formatText({ feature: "length", value: "<20", times: 2.1 })).toBe("Clips under 20 s get 2.1x normal");
    expect(formatText({ feature: "length", value: "50+", times: 0.4 })).toBe("Clips of 50 s or more get 0.4x normal");
  });
  it("skriver titelns typ i ord", () => {
    expect(formatText({ feature: "title", value: "question", times: 1.8 })).toBe("Titles that ask a question get 1.8x normal");
    expect(formatText({ feature: "title", value: "number", times: 1.8 })).toBe("Titles with a number get 1.8x normal");
    expect(formatText({ feature: "title", value: "statement", times: 1.8 })).toBe("Titles without a question or a number get 1.8x normal");
  });
});

describe("notFetched", () => {
  const old = [{ handle: "a", checked_at: "1" }, { handle: "b", checked_at: "1" }];
  it("är sant bara när inget konto är nytt eller har en ny tid", () => {
    expect(notFetched(old, old)).toBe(true);
    expect(notFetched(old, [old[0], { handle: "b", checked_at: "2" }])).toBe(false);
    expect(notFetched(old, [...old, { handle: "c", checked_at: "1" }])).toBe(false);
  });
});

describe("undoError", () => {
  // Serverns texter i campaign/profiles_api.py.
  const CLASH = "The app's shortest clip must be at least 1 second and shorter than the longest.";
  const OUTSIDE = "The app must clip within what the campaign allows: 15–60 s.";
  const REPLACED = "A newer change to the same setting replaced this one. Undo the newer one.";
  const refused = (text: string, status = 400) => Object.assign(new Error(text), { status });
  const min = { key: "clip.min_seconds", status: "active" as const };
  const max = { key: "clip.max_seconds", status: "active" as const };

  it("säger att den andra längden ska ångras först när längderna krockar", () => {
    expect(undoError("clip.min_seconds", [min, max], refused(CLASH))).toBe("Undo the other length first, then this one.");
    expect(undoError("clip.max_seconds", [min, max], refused(CLASH))).toBe("Undo the other length first, then this one.");
  });
  it("visar serverns text när den andra längden inte har en ändring att ångra", () => {
    expect(undoError("clip.min_seconds", [min], refused(CLASH))).toBe(CLASH);
    expect(undoError("clip.min_seconds", [min, { ...max, status: "undone" }], refused(CLASH))).toBe(CLASH);
  });
  it("visar serverns text för alla andra fel", () => {
    expect(undoError("clip.min_seconds", [min, max], refused(OUTSIDE))).toBe(OUTSIDE);
    expect(undoError("clip.min_seconds", [min, max], refused(REPLACED))).toBe(REPLACED);
    expect(undoError("edit.cold_open", [min, max], refused("Broken."))).toBe("Broken.");
  });
});
