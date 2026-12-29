import { describe, expect, it } from "vitest";
import {
  adviceAfterSave,
  cutWords,
  ease,
  fillerCuts,
  historyReducer,
  keptPieces,
  newHistory,
  MAX_KEYFRAMES,
  normalizeCuts,
  outputWords,
  pages,
  pageTimes,
  pauseCuts,
  recipeLength,
  removeFillers,
  removeKeyframe,
  setKeyframe,
  sourceTime,
  swapChoices,
  valueAt,
  type Keyframe,
  type MediaFile,
  type MediaTrack,
  type Track,
  type MusicTrack,
  type CaptionTrack,
  type Recipe,
  type RecipeWord,
} from "./recipe";

const w = (text: string, start: number, end: number): RecipeWord => ({ text, start, end });

// Ett klipp på 10 s ur källan 100-110 s, 30 bildrutor i sekunden. Tiderna ligger på hela bildrutor.
function recipe(words: RecipeWord[], cuts: Recipe["cuts"] = []): Recipe {
  const captions: CaptionTrack = {
    id: "captions",
    type: "captions",
    enabled: true,
    preset: "box",
    words_per_page: 3,
    max_lines: 2,
    animation: "word-highlight",
    position: { x: 0.5, y: 0.7 },
    style: {
      font: "Montserrat",
      size: 0.055,
      spoken: "#FFFFFF",
      active: "#FFD400",
      upcoming: "#FFFFFF",
      stroke: "#000000",
      stroke_width: 0.006,
      shadow: true,
      box: null,
      uppercase: true,
    },
    words,
  };
  return {
    version: 1,
    rendered_version: null,
    clip_id: 7,
    source: { kind: "vod", file: "work/1/1.mp4", in: 100, out: 110, min: 0, max: 500, offset: 0, width: 1920, height: 1080, fps: 30 },
    format: { width: 1080, height: 1920, fps: 30 },
    layout: { mode: "stacked", webcam: null, game: null, split: 0.4 },
    cuts,
    cold_open: null,
    tracks: [captions, { id: "rubrik", type: "text", role: "headline", text: "Rubrik" }],
  };
}

const WORDS = [w("hej", 0, 0.5), w("du", 1, 1.5), w("där", 2, 2.5), w("vad", 3, 3.5)];

describe("A2: stryka ett ord", () => {
  it("tar bort just ordets intervall, klippet blir så mycket kortare och senare ord flyttas fram", () => {
    const before = recipe(WORDS);
    const after = cutWords(before, [1]);
    expect(after.cuts).toEqual([{ start: 1, end: 1.5, why: "ord" }]);
    expect(recipeLength(before)).toBe(10);
    expect(recipeLength(after)).toBeCloseTo(9.5, 6);
    expect(keptPieces(after)).toEqual([
      [0, 1],
      [1.5, 10],
    ]);
    const out = outputWords(after);
    expect(out.map((x) => x.text)).toEqual(["hej", "där", "vad"]);
    expect(out[0]).toMatchObject({ start: 0, end: 0.5 });
    expect(out[1]).toMatchObject({ start: 1.5, end: 2 });
    expect(out[2]).toMatchObject({ start: 2.5, end: 3 });
  });

  it("ett ord räknas som borttaget först när mer än halva ordet ligger i cuts", () => {
    const half = recipe(WORDS, [{ start: 1, end: 1.25, why: "hand" }]);
    expect(outputWords(half).map((x) => x.text)).toContain("du");
    const more = recipe(WORDS, [{ start: 1, end: 1.3, why: "hand" }]);
    expect(outputWords(more).map((x) => x.text)).not.toContain("du");
  });

  it("sourceTime går från det färdiga klippet till källans tid", () => {
    const r = cutWords(recipe(WORDS), [1]);
    expect(sourceTime(r, 0.5)).toBeCloseTo(100.5, 6);
    expect(sourceTime(r, 1.2)).toBeCloseTo(101.7, 6);
  });

  it("halva bildrutor avrundas till jämnt tal, som servern", () => {
    // Facit från _frame i campaign/timemap.py.
    const facit: [number, number, number][] = [[25, 0.02, 0], [25, 0.06, 0.08], [25, 0.1, 0.08], [25, 0.14, 0.16], [25, 3.14, 3.12], [25, 3.18, 3.2], [30, 0.05, 0.066667], [30, 0.083333, 0.066667], [60, 0.025, 0.033333], [29.97, 0.05005, 0.033367]];
    for (const [fps, t, want] of facit) {
      const r = recipe(WORDS);
      expect(keptPieces({ ...r, source: { ...r.source, fps }, cold_open: [t, 5] })[0][0], `${t} vid ${fps} fps`).toBe(want);
    }
  });

  it("cold open läggs först, och dess ord visas två gånger", () => {
    const r = { ...recipe(WORDS), cold_open: [3, 3.5] as [number, number] };
    expect(keptPieces(r)[0]).toEqual([3, 3.5]);
    expect(recipeLength(r)).toBeCloseTo(10.5, 6);
    expect(outputWords(r).map((x) => x.text)).toEqual(["vad", "hej", "du", "där", "vad"]);
  });
});

describe("A3: normalizeCuts", () => {
  it("intervall som rör vid varandra eller överlappar blir ett", () => {
    expect(
      normalizeCuts(
        [
          { start: 2, end: 3, why: "ord" },
          { start: 1, end: 2, why: "ord" },
        ],
        10
      )
    ).toEqual([{ start: 1, end: 3, why: "ord" }]);
    expect(
      normalizeCuts(
        [
          { start: 1, end: 2, why: "ord" },
          { start: 2.0005, end: 2.5, why: "paus" },
          { start: 2.4, end: 4, why: "hand" },
        ],
        10
      )
    ).toEqual([{ start: 1, end: 4, why: "ord" }]);
  });

  it("klipper till klippets längd och tar bort intervall kortare än 0,02 s", () => {
    expect(
      normalizeCuts(
        [
          { start: -1, end: 0.5, why: "hand" },
          { start: 5, end: 5.01, why: "hand" },
          { start: 9, end: 12, why: "hand" },
        ],
        10
      )
    ).toEqual([
      { start: 0, end: 0.5, why: "hand" },
      { start: 9, end: 10, why: "hand" },
    ]);
  });
});

describe("utfyllnadsord och pauser", () => {
  const words = [w("so", 0, 0.5), w("Um,", 0.5, 0.8), w("ok", 0.8, 1.2), w("uhh", 1.2, 3), w("yes", 4, 4.5)];

  it("fillerCuts tar utfyllnadsord som timemap, inte de som är längre än 1,2 s", () => {
    expect(fillerCuts(recipe(words))).toEqual([{ start: 0.5, end: 0.8, why: "utfyllnad" }]);
  });

  it("pauseCuts stryker luckor över 0,6 s utom 0,15 s på varje sida", () => {
    const cuts = pauseCuts(recipe(words));
    expect(cuts).toHaveLength(1);
    expect(cuts[0].start).toBeCloseTo(3.15, 6);
    expect(cuts[0].end).toBeCloseTo(3.85, 6);
    expect(cuts[0].why).toBe("paus");
  });
});

describe("A4 och historiken", () => {
  const words = [w("um", 0, 0.3), w("hej", 0.3, 0.6), w("uh", 0.6, 0.9), w("du", 0.9, 1.2), w("erm", 1.5, 1.8)];

  it("ångra efter Ta bort utfyllnadsord tar tillbaka alla ord i ett steg", () => {
    const start = recipe(words);
    let h = newHistory(start);
    h = historyReducer(h, { type: "apply", recipe: removeFillers(h.present) });
    expect(outputWords(h.present).map((x) => x.text)).toEqual(["hej", "du"]);
    expect(h.past).toHaveLength(1);
    h = historyReducer(h, { type: "undo" });
    expect(h.present.cuts).toEqual([]);
    expect(outputWords(h.present).map((x) => x.text)).toEqual(["um", "hej", "uh", "du", "erm"]);
  });

  it("samma merge-nyckel i följd blir ett steg, en annan nyckel ett nytt", () => {
    const at = (y: number) => {
      const r = recipe(WORDS);
      const cap = r.tracks[0] as CaptionTrack;
      return { ...r, tracks: [{ ...cap, position: { x: 0.5, y } }, ...r.tracks.slice(1)] };
    };
    let h = newHistory(at(0.7));
    h = historyReducer(h, { type: "apply", recipe: at(0.6), merge: "drag-captions" });
    h = historyReducer(h, { type: "apply", recipe: at(0.5), merge: "drag-captions" });
    expect(h.past).toHaveLength(1);
    h = historyReducer(h, { type: "apply", recipe: at(0.4), merge: "drag-rubrik" });
    expect(h.past).toHaveLength(2);
    h = historyReducer(h, { type: "apply", recipe: at(0.3) });
    h = historyReducer(h, { type: "apply", recipe: at(0.2) });
    expect(h.past).toHaveLength(4);
    h = historyReducer(h, { type: "undo" });
    h = historyReducer(h, { type: "undo" });
    h = historyReducer(h, { type: "undo" });
    expect((h.present.tracks[0] as CaptionTrack).position.y).toBe(0.5);
    // Efter ångra börjar en ny dragning ett nytt steg.
    const again = historyReducer(h, { type: "apply", recipe: at(0.45), merge: "drag-captions" });
    expect(again.past).toHaveLength(2);
  });

  it("gör om tar tillbaka det ångrade, och en ny ändring tömmer gör om", () => {
    let h = newHistory(recipe(WORDS));
    h = historyReducer(h, { type: "apply", recipe: cutWords(h.present, [0]) });
    h = historyReducer(h, { type: "undo" });
    expect(h.future).toHaveLength(1);
    h = historyReducer(h, { type: "redo" });
    expect(h.present.cuts).toHaveLength(1);
    h = historyReducer(h, { type: "undo" });
    h = historyReducer(h, { type: "apply", recipe: cutWords(h.present, [2]) });
    expect(h.future).toHaveLength(0);
    expect(historyReducer(newHistory(recipe(WORDS)), { type: "undo" }).past).toHaveLength(0);
  });

  it("ångra behåller den sparade versionen, och reset byter bara present", () => {
    let h = newHistory(recipe(WORDS));
    h = historyReducer(h, { type: "apply", recipe: cutWords(h.present, [0]) });
    h = historyReducer(h, { type: "reset", recipe: { ...h.present, version: 2 } });
    expect(h.past).toHaveLength(1);
    h = historyReducer(h, { type: "undo" });
    expect(h.present.version).toBe(2);
    expect(h.present.cuts).toEqual([]);
  });
});

describe("A5: sidor", () => {
  const many = ["one", "two", "three", "four", "five", "six", "seven"].map((t, i) => w(t, i * 0.3, i * 0.3 + 0.25));

  it("med 3 ord per sida visas aldrig fler än 3 ord och aldrig fler än 2 rader", () => {
    const result = pages(many, 3, 2);
    expect(result.map((p) => p.flat().length)).toEqual([3, 3, 1]);
    for (const page of result) {
      expect(page.length).toBeLessThanOrEqual(2);
      expect(page.flat().length).toBeLessThanOrEqual(3);
    }
  });

  it("en sida över 14 tecken delas vid ordet ceil(n/2), annars en rad, och max_lines 1 ger alltid en rad", () => {
    // "one two three" är 13 tecken, "four five six" 13, "seven" 5.
    expect(pages(many, 3, 2).map((p) => p.length)).toEqual([1, 1, 1]);
    const long = [w("someone", 0, 0.2), w("really", 0.2, 0.4), w("loud", 0.4, 0.6)];
    expect(pages(long, 3, 2)[0].map((line) => line.map((x) => x.text))).toEqual([["someone", "really"], ["loud"]]);
    expect(pages(long, 3, 1)[0]).toHaveLength(1);
  });

  it("en lucka på minst 0,5 s börjar en ny sida", () => {
    const gap = [w("a", 0, 0.2), w("b", 0.7, 0.9), w("c", 0.9, 1)];
    expect(pages(gap, 3, 2).map((p) => p.flat().length)).toEqual([1, 2]);
  });

  it("en sida visas till nästa sidas start, men högst 0,8 s efter sista ordets slut", () => {
    const gap = [w("a", 0, 0.2), w("b", 2, 2.2)];
    expect(pageTimes(pages(gap, 3, 2))).toEqual([
      { start: 0, end: 1 },
      { start: 2, end: 3 },
    ]);
    const first = pageTimes(pages(many, 3, 2))[0];
    expect(first.start).toBe(0);
    expect(first.end).toBeCloseTo(0.9, 6);
  });
});


describe("A4: nyckelbilder och kurvor", () => {
  const base = { x: 0.5, y: 0.3, scale: 1, rotate: 0, opacity: 1 };
  const kfs = (e: Keyframe["ease"]): Keyframe[] => [
    { t: 1, x: 0.2, y: 0.2, ease: e },
    { t: 3, x: 0.8, y: 0.6, opacity: 0 },
  ];

  it("ger värdet i första och sista nyckelbilden, och före och efter dem", () => {
    for (const e of ["linear", "in", "out", "in-out"] as const) {
      expect(valueAt(kfs(e), base, 1)).toMatchObject({ x: 0.2, y: 0.2, scale: 1, opacity: 1 });
      expect(valueAt(kfs(e), base, 3)).toMatchObject({ x: 0.8, y: 0.6, opacity: 0 });
      expect(valueAt(kfs(e), base, 0)).toMatchObject({ x: 0.2, y: 0.2 });
      expect(valueAt(kfs(e), base, 9)).toMatchObject({ x: 0.8, y: 0.6 });
    }
  });

  it("använder kurvan på den första av två nyckelbilder mellan dem", () => {
    // u = 0,25 halvvägs till mitten: linear 0,25, in 0,0625, out 0,4375, in-out 0,15625.
    const at = (e: Keyframe["ease"]) => valueAt(kfs(e), base, 1.5).x;
    expect(at("linear")).toBeCloseTo(0.2 + 0.6 * 0.25, 9);
    expect(at("in")).toBeCloseTo(0.2 + 0.6 * 0.0625, 9);
    expect(at("out")).toBeCloseTo(0.2 + 0.6 * 0.4375, 9);
    expect(at("in-out")).toBeCloseTo(0.2 + 0.6 * 0.15625, 9);
    expect(at(undefined)).toBeCloseTo(at("linear"), 9);
    // opacity saknas i den första: spårets värde 1 till 0.
    expect(valueAt(kfs("linear"), base, 2).opacity).toBeCloseTo(0.5, 9);
  });

  it("utan nyckelbilder ger spårets värden, och samma t: den sista vinner", () => {
    expect(valueAt(undefined, base, 2)).toEqual(base);
    expect(valueAt([{ t: 2, x: 0.9 }, { t: 1, x: 0.1 }, { t: 2, x: 0.7 }], base, 5).x).toBe(0.7);
    expect(valueAt([{ t: 2, x: 0.9 }, { t: 1, x: 0.1 }], base, 1.5).x).toBeCloseTo(0.5, 9);
  });

  it("ease följer formlerna och håller u inom 0-1", () => {
    expect(ease("in", 0.5)).toBe(0.25);
    expect(ease("out", 0.5)).toBe(0.75);
    expect(ease("in-out", 0.5)).toBe(0.5);
    expect(ease("linear", 2)).toBe(1);
    expect(ease("in", -1)).toBe(0);
  });

  it("setKeyframe byter den på samma tid och sorterar, removeKeyframe tar bort den", () => {
    let list = setKeyframe(undefined, { t: 2, x: 0.1 });
    list = setKeyframe(list, { t: 1, x: 0.3 });
    list = setKeyframe(list, { t: 2.0004, x: 0.9 });
    expect(list).toEqual([{ t: 1, x: 0.3 }, { t: 2.0004, x: 0.9 }]);
    expect(removeKeyframe(list, 1)).toEqual([{ t: 2.0004, x: 0.9 }]);
    const full = Array.from({ length: MAX_KEYFRAMES }, (_, i) => ({ t: i }));
    expect(setKeyframe(full, { t: 999 })).toHaveLength(MAX_KEYFRAMES);
  });
});

describe("A14: ångra nyckelbild och musikspår", () => {
  it("ångra efter en ny nyckelbild tar bort den i ett steg", () => {
    const start = recipe(WORDS);
    const withText: Recipe = { ...start, tracks: [...start.tracks, { id: "t1", type: "text", text: "x", start: 0, end: 5 }] };
    let h = newHistory(withText);
    const kf = withText.tracks.map((tr) => (tr.id === "t1" && tr.type === "text" ? { ...tr, keyframes: setKeyframe(tr.keyframes, { t: 1, x: 0.2 }) } : tr));
    h = historyReducer(h, { type: "apply", recipe: { ...withText, tracks: kf } });
    h = historyReducer(h, { type: "undo" });
    expect(h.present.tracks.find((tr) => tr.id === "t1")).not.toHaveProperty("keyframes");
    expect(h.past).toHaveLength(0);
  });

  it("ångra efter ett nytt musikspår tar bort det i ett steg", () => {
    const start = recipe(WORDS);
    const music: MusicTrack = { id: "m1", type: "music", src: "lat1", start: 0, end: null, offset: 0, volume: 0.25, duck: true, fade_in: 0.5, fade_out: 1 };
    let h = newHistory(start);
    h = historyReducer(h, { type: "apply", recipe: { ...start, tracks: [...start.tracks, music] } });
    expect(h.present.tracks.some((tr) => tr.type === "music")).toBe(true);
    h = historyReducer(h, { type: "undo" });
    expect(h.present.tracks.some((tr) => tr.type === "music")).toBe(false);
    expect(h.past).toHaveLength(0);
  });
});

describe("adviceAfterSave", () => {
  it("shows the advice from the save answer", () => {
    expect(adviceAfterSave(["Old advice."], { advice: ["New advice."] })).toEqual(["New advice."]);
    expect(adviceAfterSave(["Old advice."], { advice: [] })).toEqual([]);
  });
  it("keeps the shown advice when the answer has none (older server)", () => {
    expect(adviceAfterSave(["Old advice."], {})).toEqual(["Old advice."]);
  });
});

describe("swapChoices", () => {
  const piece = (id: string, src: string, group?: string): Track =>
    ({ id, type: "media", kind: "video", src, start: 0, end: 1, transform: { x: 0.5, y: 0.5, scale: 1, rotate: 0 }, group }) as MediaTrack;
  const file = (src: string): MediaFile => ({ src, kind: "video", width: 720, height: 720, duration_s: 2 }) as MediaFile;

  it("visar inte bilder som en annan bit i montaget redan använder, men behåller bitens egen", () => {
    const tracks = [piece("m1", "a.mp4", "montage"), piece("m2", "b.mp4", "montage"), piece("x", "c.mp4")];
    const files = ["a.mp4", "b.mp4", "c.mp4", "d.mp4"].map(file);
    expect(swapChoices(files, tracks, tracks[0] as MediaTrack).map((f) => f.src)).toEqual(["a.mp4", "c.mp4", "d.mp4"]);
  });
});
