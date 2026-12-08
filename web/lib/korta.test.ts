import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "./api";
import { stageText } from "./projects";
import { fillerCuts, mediaLanes, mutedAt, outputWords, pauseCuts, swapMedia, type MediaFile, type MediaTrack, type Recipe, type Track } from "./recipe";

const media = (id: string, over: Partial<MediaTrack> = {}): MediaTrack => ({
  id,
  type: "media",
  kind: "video",
  src: `editor_media/7/${id}.mp4`,
  start: 1,
  end: 1.5,
  transform: { x: 0.5, y: 0.5, scale: 1, rotate: 0 },
  ...over,
});

describe("Byt bild i montaget", () => {
  it("byter src och kind och behåller tiderna och övriga fält", () => {
    const tr = media("m1", { group: "montage", keyframes: [{ t: 1, opacity: 1 }] });
    const file: MediaFile = { src: "editor_media/7/bild.png", kind: "image", width: 1080, height: 1080, duration_s: null, url: "/x" };
    expect(swapMedia(tr, file)).toEqual({ ...tr, src: "editor_media/7/bild.png", kind: "image" });
  });
});

describe("montagets rad i tidslinjen", () => {
  it("lägger alla montage-poster på en rad och andra media på en rad var", () => {
    const a = media("a", { group: "montage" });
    const b = media("b");
    const c = media("c", { group: "montage" });
    const music: Track = { id: "mu", type: "music", src: "x/y.mp3", start: 0, end: null, offset: 0, volume: 1, fade_in: 0, fade_out: 0, duck: false } as Track;
    expect(mediaLanes([a, music, b, c])).toEqual([{ montage: true, tracks: [a, c] }, { montage: false, tracks: [b] }]);
  });

  it("ger ingen montage-rad utan montage", () => {
    const b = media("b");
    expect(mediaLanes([b])).toEqual([{ montage: false, tracks: [b] }]);
  });
});

describe("mute i förhandsvisningen", () => {
  it("är tyst inom ett intervall och hörs utanför", () => {
    const mute: [number, number][] = [[5, 12]];
    expect([mutedAt(mute, 4.9), mutedAt(mute, 5), mutedAt(mute, 11.9), mutedAt(mute, 12), mutedAt(undefined, 6)]).toEqual([false, true, true, false, false]);
  });
});

describe("orden inom mute", () => {
  it("döljs i outputWords när ordet börjar inom mute, som vid renderingen", () => {
    const w = (text: string, start: number) => ({ text, start, end: start + 0.4 });
    const recipe = {
      source: { in: 0, out: 10, min: 0, max: 10, offset: null, width: 1920, height: 1080, fps: 30 },
      format: { width: 1080, height: 1920, fps: 30 },
      layout: { mode: "stacked", webcam: null, game: null, split: 0.4 },
      cuts: [],
      cold_open: null,
      tracks: [{ id: "captions", type: "captions", words: [w("poäng", 1), w("slut", 4.8), w("nästa", 5), w("tal", 7)] }],
      mute: [[5, 10]],
    } as unknown as Recipe;
    expect(outputWords(recipe).map((x) => x.text)).toEqual(["poäng", "slut"]);
  });
});

describe("Cut fillers och Cut pauses inom mute", () => {
  it("ser inte ord inom mute, så inga cuts hamnar i montaget", () => {
    const w = (text: string, start: number, end = start + 0.4) => ({ text, start, end });
    const recipe = {
      source: { in: 0, out: 10, min: 0, max: 10, offset: null, width: 1920, height: 1080, fps: 30 },
      format: { width: 1080, height: 1920, fps: 30 },
      layout: { mode: "stacked", webcam: null, game: null, split: 0.4 },
      cuts: [],
      cold_open: null,
      tracks: [{ id: "captions", type: "captions", words: [w("poäng", 1), w("um", 1.8, 2.1), w("um", 6, 6.3), w("tal", 8)] }],
      mute: [[5, 10]],
    } as unknown as Recipe;
    expect(fillerCuts(recipe)).toEqual([{ start: 1.8, end: 2.1, why: "utfyllnad" }]);
    expect(pauseCuts(recipe)).toEqual([]);
  });
});

describe("knappen Make short clips", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("anropar POST /api/campaign/runs/{id}/short-clips", async () => {
    const spy = vi.fn(async () => new Response(JSON.stringify({ started: true }), { status: 202 }));
    vi.stubGlobal("fetch", spy);
    expect(await api.campaign.runs.shortClips(42)).toEqual({ started: true });
    const [url, init] = spy.mock.calls[0] as unknown as [string, RequestInit];
    expect([url, init.method]).toEqual(["/api/campaign/runs/42/short-clips", "POST"]);
  });
});

describe("steget finish", () => {
  it("visar ett namn, inte ett rått id, och säger inte bara kampanjklar", () => {
    expect(stageText("finish", null)).toBe("Finishing the clips");
  });
});
