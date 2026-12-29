import { describe, expect, it } from "vitest";
import type { Recipe, TextTrack } from "@/lib/recipe";
import {
  dragIn,
  isCut,
  locate,
  moveIn,
  coverRect,
  duckGain,
  faceXAt,
  mediaAt,
  moveSpan,
  placeAt,
  relToOutput,
  textAnim,
  zoomView,
  fitBox,
  panelAspect,
  outputAt,
  place,
  restoreSpan,
  snapCenter,
  splitTrack,
  toPixels,
} from "./editorMath";

const words = [
  { start: 0, end: 0.5 },
  { start: 0.6, end: 1.0 },
  { start: 1.2, end: 1.6 },
  { start: 2.0, end: 2.4 },
];

describe("isCut", () => {
  it("räknar ordet som struket när mer än halva ligger i cuts", () => {
    expect(isCut({ start: 0, end: 1 }, [{ start: 0.4, end: 1 }])).toBe(true);
    expect(isCut({ start: 0, end: 1 }, [{ start: 0.5, end: 1 }])).toBe(false);
  });
});

describe("restoreSpan", () => {
  it("delar ett cut som täcker ordet och lämnar andra", () => {
    const cuts = [
      { start: 0, end: 2, why: "ord" as const },
      { start: 3, end: 4, why: "paus" as const },
    ];
    expect(restoreSpan(cuts, { start: 0.6, end: 1.0 })).toEqual([
      { start: 0, end: 0.6, why: "ord" },
      { start: 1.0, end: 2, why: "ord" },
      { start: 3, end: 4, why: "paus" },
    ]);
  });

  it("ett återlagt ord mitt i en klippning: övergången ligger kvar vid klippningens slut", () => {
    const flash = { start: 0, end: 2, why: "ord" as const, transition: "flash" as const, fx: true as const };
    expect(restoreSpan([flash], { start: 0.6, end: 1 })).toEqual([{ start: 0, end: 0.6, why: "ord" }, { ...flash, start: 1 }]);
    const none = { start: 0, end: 2, why: "hand" as const, transition: "none" as const };
    expect(restoreSpan([none], { start: 0.6, end: 1 })).toEqual([{ start: 0, end: 0.6, why: "hand" }, { ...none, start: 1 }]);
    // Bara en halva blir kvar: den behåller övergången.
    expect(restoreSpan([flash], { start: 1.6, end: 2 })).toEqual([{ ...flash, end: 1.6 }]);
    expect(restoreSpan([flash], { start: 0, end: 0.4 })).toEqual([{ ...flash, start: 0.4 }]);
  });
});

describe("locate och outputAt", () => {
  const pieces = [
    [5, 6],
    [0, 2],
    [3, 4],
  ] as const;
  it("hittar biten för den färdiga tiden och tillbaka", () => {
    expect(locate([...pieces], 0.5)).toEqual({ index: 0, rel: 5.5 });
    expect(locate([...pieces], 2.5)).toEqual({ index: 1, rel: 1.5 });
    expect(locate([...pieces], 3.5)).toEqual({ index: 2, rel: 3.5 });
    expect(locate([...pieces], 99)).toEqual({ index: 2, rel: 4 });
    expect(outputAt([...pieces], 2, 3.5)).toBeCloseTo(3.5);
    expect(outputAt([...pieces], 1, 1.5)).toBeCloseTo(2.5);
  });
});

describe("splitTrack", () => {
  const track = { id: "t1", type: "text", text: "hej", start: 1, end: 5 } as unknown as TextTrack;
  it("delar vid tiden och ger nytt id", () => {
    const parts = splitTrack(track, 3, 10, "t2");
    expect(parts?.[0]).toMatchObject({ id: "t1", start: 1, end: 3 });
    expect(parts?.[1]).toMatchObject({ id: "t2", start: 3, end: 5 });
    expect(splitTrack(track, 6, 10, "t2")).toBeNull();
  });
});

describe("moveIn", () => {
  it("flyttar cuts, ord och fria textlager så att de ligger kvar i källan", () => {
    const recipe = {
      source: { in: 10, out: 20 },
      cuts: [
        { start: 0.5, end: 1, why: "ord" },
        { start: 4, end: 5, why: "ord" },
      ],
      cold_open: null,
      tracks: [
        { id: "captions", type: "captions", words: [{ text: "a", start: 3, end: 3.5 }] },
        { id: "t1", type: "text", text: "x", start: 4, end: 6 },
        { id: "rubrik", type: "text", role: "headline", text: "h" },
      ],
    } as unknown as Recipe;
    const next = moveIn(recipe, 12) as unknown as {
      source: { in: number };
      cuts: unknown[];
      tracks: { words?: unknown[]; start?: number; end?: number }[];
    };
    expect(next.source.in).toBe(12);
    expect(next.cuts).toEqual([{ start: 2, end: 3, why: "ord" }]);
    expect(next.tracks[0].words).toEqual([{ text: "a", start: 1, end: 1.5 }]);
    expect(next.tracks[1]).toMatchObject({ start: 2, end: 4 });
    expect(next.tracks[2]).not.toHaveProperty("start");
  });
});

describe("moveIn med montage", () => {
  it("flyttar mute, montagets bitar och musiken med, men inte annan media", () => {
    const recipe = {
      source: { in: 10, out: 30 },
      cuts: [],
      cold_open: null,
      mute: [[6, 14]],
      tracks: [
        { id: "m1", type: "media", group: "montage", start: 6, end: 6.5 },
        { id: "m2", type: "media", group: "montage", start: 6.5, end: null },
        { id: "b", type: "media", start: 3, end: 4 },
        { id: "mu", type: "music", start: 6, end: 14 },
      ],
    } as unknown as Recipe;
    const next = moveIn(recipe, 11) as unknown as { mute: number[][]; tracks: { start: number; end: number | null }[] };
    expect(next.mute).toEqual([[5, 13]]);
    // Servern kräver start >= 0: mute före nya in-punkten kortas eller tas bort.
    expect((moveIn({ ...recipe, mute: [[0, 1], [6, 14]] }, 17) as unknown as { mute: number[][] }).mute).toEqual([[0, 7]]);
    expect(next.tracks.map((t) => [t.start, t.end])).toEqual([
      [5, 5.5],
      [5.5, null],
      [3, 4],
      [5, 13],
    ]);
  });
});

describe("moveIn med effekter", () => {
  const key = (t: number, zoom: number) => ({ t, zoom, x: 0.500001, y: 0.5, ease: "in-out" });
  const zoom = (at: number) => [key(at - 0.25, 1), key(at, 1.125), key(at + 1, 1.125), key(at + 1.5, 1)];
  const sfx = (id: string, start: number, group?: string) => ({ id, type: "sfx", src: "_effekter/small-1.wav", start, volume: 0.5, ...(group && { group }) });
  const make = (tracks: unknown[], layout: object = { mode: "fit" }) =>
    ({ source: { in: 10, out: 40 }, cuts: [], cold_open: null, layout, tracks }) as unknown as Recipe;
  const own = { t: 1, zoom: 1.5, x: 0.5, y: 0.5, ease: "in-out" };
  const inherited = { t: 2, zoom: 1.5, x: 0.500001, y: 0.5, ease: "linear" };

  it.each([12, 8])("ljuden och zoomen ligger kvar i källan när starten blir %d", (nextIn) => {
    const d = nextIn - 10;
    const next = moveIn(make([sfx("fx1", 4, "effects"), sfx("fx2", 6, "effects")], { mode: "fit", keyframes: zoom(6) }), nextIn);
    expect(next.tracks).toEqual([sfx("fx1", 4 - d, "effects"), sfx("fx2", 6 - d, "effects")]);
    expect(next.layout).toEqual({ mode: "fit", keyframes: zoom(6 - d) });
  });

  it("tar bort ljud före början och hela zoomen när dess första nyckelbild hamnar före början", () => {
    const tracks = [sfx("fx1", 4, "effects"), sfx("fx2", 6, "effects"), sfx("fx3", 20, "effects")];
    // Smällen vid 6 ligger precis på den nya starten, men zoomen börjar 0,25 s tidigare.
    const next = moveIn(make(tracks, { mode: "fit", keyframes: [...zoom(6), ...zoom(20)] }), 16);
    expect(next.tracks).toEqual([sfx("fx2", 0, "effects"), sfx("fx3", 14, "effects")]);
    expect(next.layout.keyframes).toEqual(zoom(14));
  });

  it("lämnar egna nyckelbilder och egna ljudeffekter, även när zoomen bredvid flyttas eller tas bort", () => {
    const recipe = make([sfx("s1", 1), sfx("s2", 2, "mina")], { mode: "fit", keyframes: [own, inherited, ...zoom(6)] });
    const next = moveIn(recipe, 12);
    expect(next.tracks).toEqual(recipe.tracks);
    expect(next.layout.keyframes).toEqual([own, inherited, ...zoom(4)]);
    expect(moveIn(recipe, 17).layout.keyframes).toEqual([own, inherited]);
  });

  it("ändrar varken layouten eller spåren utan effekter", () => {
    for (const layout of [{ mode: "fit" }, { mode: "fit", keyframes: [own] }]) {
      const recipe = make([sfx("s1", 1)], layout);
      expect(moveIn(recipe, 12)).toEqual({ ...recipe, source: { in: 12, out: 40 } });
    }
  });
});

describe("snapCenter och toPixels", () => {
  it("fäster vid mitten och räknar om till pixlar", () => {
    expect(snapCenter(0.51)).toEqual({ value: 0.5, snapped: true });
    expect(snapCenter(0.6).snapped).toBe(false);
    expect(toPixels([0.5, 0.25, 0.25, 0.5], 1920, 1080)).toEqual([960, 270, 480, 540]);
  });
});

describe("coverRect", () => {
  it("skär bort sidorna när rutan är bredare än målet, annars topp och botten", () => {
    expect(coverRect([0, 0, 1, 1], 1920, 1080, 9 / 16)).toEqual([656.25, 0, 607.5, 1080]);
    expect(coverRect([0, 0, 0.25, 1], 1920, 1080, 1)).toEqual([0, 300, 480, 480]);
  });
});

describe("place", () => {
  it("flyttar undertexten och ett fritt textlager, men aldrig rubriken", () => {
    const recipe = {
      tracks: [
        { id: "captions", type: "captions", position: { x: 0.5, y: 0.7 }, style: { size: 0.055 } },
        { id: "t1", type: "text", text: "x" },
        { id: "rubrik", type: "text", role: "headline", text: "h" },
      ],
    } as unknown as Recipe;
    let next = place(recipe, "captions", { y: 1.4, scale: 0.5 });
    expect(next.tracks[0]).toMatchObject({ position: { x: 0.5, y: 1 }, style: { size: 0.15 } });
    next = place(next, "t1", { x: 0.2, scale: 2 });
    expect(next.tracks[1]).toMatchObject({ transform: { x: 0.2, y: 0.3, scale: 2, rotate: 0 } });
    expect(place(next, "rubrik", { x: 0.1 }).tracks[2]).toEqual(recipe.tracks[2]);
  });
});

describe("fitBox", () => {
  it("ger rutan panelens form med samma mitt, inom bilden", () => {
    const [x, y, w, h] = fitBox([0.8, 0.8, 0.3, 0.3], panelAspect("webcam", 0.4), 1920, 1080);
    expect((w * 1920) / (h * 1080)).toBeCloseTo(1080 / (1920 * 0.4), 6);
    expect(x + w).toBeLessThanOrEqual(1 + 1e-9);
    expect(y + h).toBeLessThanOrEqual(1 + 1e-9);
  });
});

describe("moveSpan", () => {
  it("flyttar hela lagret, start eller slut, inom klippet", () => {
    expect(moveSpan({ start: 1, end: 3 }, "move", 2, 10)).toEqual({ start: 3, end: 5 });
    expect(moveSpan({ start: 1, end: 3 }, "move", 9, 10)).toEqual({ start: 8, end: 10 });
    expect(moveSpan({ start: 1, end: 3 }, "move", -5, 10)).toEqual({ start: 0, end: 2 });
    expect(moveSpan({ start: 1, end: 3 }, "start", 5, 10)).toEqual({ start: 2.9, end: 3 });
    expect(moveSpan({ start: 1, end: 3 }, "end", 20, 10)).toEqual({ start: 1, end: 10 });
  });
});

describe("relToOutput", () => {
  it("ger tiden på det färdiga klippet för en tid i receptet, och hoppar över cold open", () => {
    const pieces = [[0, 2], [3, 5]] as const;
    expect(relToOutput([...pieces], 4, false)).toBeCloseTo(3);
    expect(relToOutput([...pieces], 2.5, false)).toBeCloseTo(2); // i ett cut: nästa bits början
    expect(relToOutput([[6, 7], [0, 2], [3, 5]], 1, true)).toBeCloseTo(2);
  });
});

describe("duckGain", () => {
  const words = [{ start: 1, end: 1.5 }, { start: 1.7, end: 2 }, { start: 4, end: 4.5 }];
  it("sänker 18 dB när ett ord sägs och i korta pauser, annars full volym", () => {
    const low = 10 ** (-18 / 20);
    expect(duckGain(words, 1.2)).toBeCloseTo(low);
    expect(duckGain(words, 1.6)).toBeCloseTo(low); // paus 0,2 s räknas som tal
    expect(duckGain(words, 3)).toBe(1);
    expect(duckGain([], 3)).toBe(1);
  });
});

describe("faceXAt", () => {
  it("räknar linjärt mellan punkterna och håller ändarna", () => {
    const pts = [{ t: 10, x: 0.2 }, { t: 11, x: 0.6 }];
    expect(faceXAt(pts, 10.5)).toBeCloseTo(0.4);
    expect(faceXAt(pts, 5)).toBe(0.2);
    expect(faceXAt(pts, 20)).toBe(0.6);
    expect(faceXAt([], 1)).toBeNull();
  });
});

describe("zoomView", () => {
  it("håller det som visas inom bilden", () => {
    expect(zoomView({ zoom: 2, x: 0.1, y: 0.9 })).toEqual({ zoom: 2, x: 0.25, y: 0.75 });
    expect(zoomView({ zoom: 1, x: 0.3, y: 0.3 })).toEqual({ zoom: 1, x: 0.5, y: 0.5 });
    expect(zoomView({ zoom: 0.5, x: 0.5, y: 0.5 }).zoom).toBe(1);
  });
});

describe("textAnim", () => {
  it("tonar in och ut, och typewriter visar tecknen efter hand", () => {
    expect(textAnim({ in: "fade", out: "fade", duration: 0.4 }, 1.2, 1, 5).opacity).toBeCloseTo(0.5);
    expect(textAnim({ in: "fade", out: "fade", duration: 0.4 }, 4.9, 1, 5).opacity).toBeCloseTo(0.25);
    expect(textAnim({ in: "typewriter", out: "none", duration: 1 }, 1.5, 1, 5).chars).toBeCloseTo(0.5);
    expect(textAnim({ in: "pop", out: "none", duration: 0.4 }, 1, 1, 5).scale).toBeLessThan(1);
    expect(textAnim({ in: "none", out: "slide-down", duration: 0.4 }, 5, 1, 5).dy).toBeGreaterThan(0);
    expect(textAnim(undefined, 3, 1, 5)).toEqual({ opacity: 1, scale: 1, dy: 0, chars: 1 });
  });
});

describe("textAnim som servern (recipe_ass._animate)", () => {
  it("pop går från skala 0 till 1 med kurvan out", () => {
    const pop = { in: "pop", out: "pop", duration: 0.4 };
    expect(textAnim(pop, 1, 1, 5).scale).toBeCloseTo(0);
    expect(textAnim(pop, 1.2, 1, 5).scale).toBeCloseTo(0.75);
    expect(textAnim(pop, 4.8, 1, 5).scale).toBeCloseTo(0.75);
  });
  it("slide-up och slide-down glider med kurvan out och tonar in", () => {
    const up = textAnim({ in: "slide-up", out: "none", duration: 0.4 }, 1.2, 1, 5);
    expect(up.dy).toBeCloseTo(0.05 * 0.25);
    expect(up.opacity).toBeCloseTo(0.5);
    const down = textAnim({ in: "none", out: "slide-down", duration: 0.4 }, 4.8, 1, 5);
    expect(down.dy).toBeCloseTo(0.05 * 0.25);
    expect(down.opacity).toBeCloseTo(0.5);
  });
  it("duration är högst halva lagrets längd", () => {
    expect(textAnim({ in: "fade", out: "none", duration: 2 }, 1.25, 1, 2).opacity).toBeCloseTo(0.5);
  });
});

describe("mediaAt", () => {
  const tracks = [
    { id: "b1", type: "media", kind: "image", src: "a.png", start: 1, end: null, transform: { x: 0.5, y: 0.5, scale: 1, rotate: 0 } },
    { id: "b2", type: "media", kind: "image", src: "b.png", start: 0, end: 2, transform: { x: 0.5, y: 0.5, scale: 1, rotate: 0 } },
  ] as unknown as Recipe["tracks"];
  it("end null betyder till klippets slut, som i Python", () => {
    expect(mediaAt(tracks, 9.9, 10).map((tr) => tr.id)).toEqual(["b1"]);
    expect(mediaAt(tracks, 1.5, 10).map((tr) => tr.id)).toEqual(["b1", "b2"]);
    expect(mediaAt(tracks, 10, 10)).toEqual([]);
  });
});

describe("placeAt", () => {
  const recipe = {
    tracks: [
      { id: "t1", type: "text", text: "x", transform: { x: 0.5, y: 0.3, scale: 1, rotate: 0 }, keyframes: [{ t: 1, x: 0.2 }] },
      { id: "t2", type: "text", text: "y" },
    ],
  } as unknown as Recipe;
  it("ändrar nyckelbilden vid spelhuvudet när spåret har nyckelbilder, annars spårets transform", () => {
    const keyed = placeAt(recipe, "t1", { x: 0.7 }, 1) as unknown as { tracks: { keyframes?: unknown[]; transform?: unknown }[] };
    expect(keyed.tracks[0].keyframes).toEqual([{ t: 1, x: 0.7, y: 0.3 }]);
    const added = placeAt(recipe, "t1", { y: 0.9, scale: 2 }, 3) as unknown as { tracks: { keyframes?: unknown[] }[] };
    expect(added.tracks[0].keyframes).toEqual([{ t: 1, x: 0.2 }, { t: 3, x: 0.2, y: 0.9, scale: 2 }]);
    const plain = placeAt(recipe, "t2", { x: 0.1 }, 3) as unknown as { tracks: { transform?: unknown }[] };
    expect(plain.tracks[1].transform).toMatchObject({ x: 0.1 });
  });
});
