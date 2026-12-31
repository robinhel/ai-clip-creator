import { describe, expect, it } from "vitest";

import type { MusicTrackInfo, Recipe } from "@/lib/recipe";
import { limitText, LIMITS, nextId, songProblem, withSound } from "./panelMath";

const recipe = (tracks: unknown[] = []) =>
  ({ source: { in: 100, out: 120 }, tracks }) as unknown as Recipe;

const song = { id: "skiimasktimmy/ton.wav", title: "Tone", mood: "hype", bpm: 120, duration_s: 30, license: "CC0" } as MusicTrackInfo;

describe("withSound", () => {
  it("lägger ett musikspår vid spelhuvudet med volym 0.25 och duck", () => {
    const out = withSound(recipe(), song, 4.2, "music")!;
    expect(out.tracks).toEqual([
      { id: "m1", type: "music", src: "skiimasktimmy/ton.wav", start: 4.2, end: null, offset: 0, volume: 0.25, duck: true, fade_in: 0.5, fade_out: 1.0 },
    ]);
  });

  it("lägger en ljudeffekt vid spelhuvudet", () => {
    const out = withSound(recipe([{ id: "s1", type: "sfx", src: "x", start: 0, volume: 0.8 }]), song, 3, "sfx")!;
    expect(out.tracks[1]).toEqual({ id: "s2", type: "sfx", src: "skiimasktimmy/ton.wav", start: 3, volume: 0.8 });
  });

  it("ger null när gränsen för spår är nådd", () => {
    const full = Array.from({ length: LIMITS.music }, (_, i) => ({ id: `m${i + 1}`, type: "music", src: "x", start: 0 }));
    expect(withSound(recipe(full), song, 0, "music")).toBeNull();
  });

  it("har plats för effekternas 60 ljud, men högst 120 spår i allt", () => {
    const many = (n: number, type: string) => recipe(Array.from({ length: n }, (_, i) => ({ id: `s${i + 1}`, type, src: "x", start: 0 })));
    expect(withSound(many(59, "sfx"), song, 0, "sfx")).not.toBeNull();
    expect(withSound(many(60, "sfx"), song, 0, "sfx")).toBeNull();
    expect(withSound(many(120, "text"), song, 0, "sfx")).toBeNull();
    expect(limitText(many(60, "sfx"), "sfx")).toBe("A clip can have at most 60 sound effects.");
    expect(limitText(many(120, "text"), "sfx")).toBe("A clip can have at most 120 layers.");
  });

  it("håller spelhuvudet inom klippet", () => {
    expect((withSound(recipe(), song, 99, "sfx")!.tracks[0] as { start: number }).start).toBe(20);
  });
});

describe("nextId", () => {
  it("tar nästa lediga nummer för prefixet", () => {
    expect(nextId(recipe([{ id: "m2" }, { id: "t7" }]), "m")).toBe("m3");
    expect(nextId(recipe(), "b")).toBe("b1");
  });
});

describe("songProblem", () => {
  const file = { name: "a.mp3" } as File;
  it("kräver fil, titel och licens", () => {
    expect(songProblem({ file: null, title: "A", license: "CC0", bpm: "" })).toBe("Choose an audio file.");
    expect(songProblem({ file, title: " ", license: "CC0", bpm: "" })).toBe("Write the song's title.");
    expect(songProblem({ file, title: "A", license: "  ", bpm: "" })).toBe("Write the song's license.");
  });
  it("kräver ett positivt BPM om det är ifyllt", () => {
    expect(songProblem({ file, title: "A", license: "CC0", bpm: "fast" })).toBe("BPM must be a number above 0.");
    expect(songProblem({ file, title: "A", license: "CC0", bpm: "128" })).toBeNull();
    expect(songProblem({ file, title: "A", license: "CC0", bpm: "" })).toBeNull();
  });
});
