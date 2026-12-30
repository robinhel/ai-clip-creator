import { describe, expect, it } from "vitest";
import type { BackgroundFile, Box, CaptionTrack, Layout, Preset, Recipe, TextTrack } from "@/lib/recipe";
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
  chosenBackground,
  defaultGame,
  loopDrift,
  loopTime,
  fitBox,
  panelAspect,
  outputAt,
  place,
  restoreSpan,
  snapCenter,
  splitTrack,
  toPixels,
} from "./editorMath";
import { effectsMoved, hasEffects } from "./effects";
import { captionHome, templateLayout, withLayout as changeLayout, withMode as changeMode } from "./layoutChange";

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

describe("delad skärm", () => {
  const preset = (id: string, size: number, words_per_page: number, max_lines: number) =>
    ({ id, name: id, animation: "word-by-word", words_per_page, max_lines, style: { font: "Anton", size } }) as Preset;
  const presets = [preset("box", 0.0375, 3, 2), preset("vit-klassisk", 0.0375, 5, 2), preset("ord-for-ord", 0.065, 3, 1), preset("ett-ord", 0.06, 1, 1)];
  const HOOK = "TJR reveals how he got EXTRA TIPS when doing DOORDASH 😳";
  const withMode = (r: Recipe, mode: Layout["mode"], hook = HOOK) => changeMode(r, mode, { presets, hook });
  const withLayout = (r: Recipe, layout: Layout) => changeLayout(r, layout, { presets, hook: HOOK });

  const caption = (id: string, y: number, patch: object = {}) => {
    const { name: _name, id: _id, ...look } = presets.find((p) => p.id === id)!;
    return { id: "captions", type: "captions", enabled: true, preset: id, ...look, position: { x: 0.5, y }, words: [], ...patch };
  };
  const clip = (mode: Layout["mode"], y: number, game: Box | null = null, patch: object = {}, id = "box") =>
    ({
      source: { width: 1920, height: 1080 },
      layout: { mode, webcam: null, game, split: 0.4 },
      tracks: [caption(id, y, patch)],
    }) as unknown as Recipe;
  const cap = (r: Recipe) => r.tracks[0] as CaptionTrack;
  const y = (r: Recipe) => cap(r).position.y;
  const spot = (r: Recipe) => [cap(r).preset, cap(r).words_per_page, y(r)];
  const shape = ([, , w, h]: Box) => (w * 1920) / (h * 1080);
  // Egen storlek: samma mall, men Robin har ändrat stilen.
  const own = { style: { font: "Anton", size: 0.05 } };

  it("förvald ruta är källans hela höjd i 9:8 i mitten, och hela bredden när källan är smalare", () => {
    const pixels = (w: number, h: number) => defaultGame("split", 0.4, w, h).map((v, i) => Math.round(v * (i % 2 ? h : w) * 100) / 100);
    expect(pixels(1920, 1080)).toEqual([352.5, 0, 1215, 1080]);
    expect(pixels(900, 1000)).toEqual([0, 100, 900, 800]);
  });

  it("byte till split ger ett ord i taget på 0.395 när undertexten står i förvalet för det gamla läget", () => {
    for (const start of [
      clip("stacked", 0.6),
      clip("stacked", 0.75, null, {}, "vit-klassisk"),
      clip("center", 0.75),
      clip("square", 0.5, null, {}, "ord-for-ord"),
    ])
      expect(spot(withMode(start, "split"))).toEqual(["ett-ord", 1, 0.395]);
  });

  it("orden, deras färger och av eller på följer med när mallen byts", () => {
    const words = [{ text: "like", start: 0, end: 1, style: { color: "#FF0000" } }];
    const next = cap(withMode(clip("stacked", 0.6, null, { words, enabled: false }), "split"));
    expect([next.words, next.enabled, next.preset]).toEqual([words, false, "ett-ord"]);
  });

  it("en egen stil behålls, och bara höjden flyttas när blocket krockar med rubrikrutan", () => {
    const start = clip("square", 0.5, null, own, "ord-for-ord");
    const next = withMode(start, "split");
    expect([cap(next).preset, cap(next).style, y(next)]).toEqual(["ord-for-ord", own.style, 0.395]);
    // Mallens stil på en egen plats är också Robins val: ovanför eller helt under rutan står den kvar.
    expect(spot(withMode(clip("stacked", 0.3), "split"))).toEqual(["box", 3, 0.3]);
    expect(spot(withMode(clip("stacked", 0.7), "split"))).toEqual(["box", 3, 0.7]);
    expect(spot(withMode(clip("square", 0.44), "split"))).toEqual(["box", 3, 0.395]);
  });

  it("ett stort block flyttas så högt att det går fritt från en hög rubrikruta", () => {
    const start = clip("square", 0.5, null, { style: { font: "Anton", size: 0.1 } });
    const next = withMode(start, "split");
    expect(y(next) + 0.1).toBeLessThanOrEqual((960 - 208 / 2) / 1920);
  });

  it("utan rubrik räknas bara skarven", () => {
    expect(y(withMode(clip("stacked", 0.45), "split", ""))).toBe(0.45);
    expect(y(withMode(clip("stacked", 0.45), "split"))).toBe(0.395);
    expect(y(withMode(clip("stacked", 0.48), "split", ""))).toBe(0.395);
  });

  it("nyckelbilder som krockar flyttas, andra står kvar, och stilen är Robins egen", () => {
    const next = withMode(clip("square", 0.5, null, { keyframes: [{ t: 0, y: 0.52 }, { t: 1, y: 0.2 }, { t: 2, scale: 1 }] }, "ord-for-ord"), "split");
    expect(cap(next).keyframes).toEqual([{ t: 0, y: 0.395 }, { t: 1, y: 0.2 }, { t: 2, scale: 1 }]);
    expect(cap(next).preset).toBe("ord-for-ord");
  });

  it("en förstorad nyckelbild flyttas helt ovanför rutan, också när den vanliga storleken går fri", () => {
    const start = clip("square", 0.3, null, { ...own, keyframes: [{ t: 0, y: 0.4 }, { t: 1, y: 0.4, scale: 3 }] }, "ett-ord");
    const next = cap(withMode(start, "split"));
    expect(next.keyframes![0].y).toBe(0.4);
    expect(next.keyframes![1].y! + (3 * 0.05) / 2).toBeLessThanOrEqual((960 - 208 / 2) / 1920);
  });

  it("ett klick på läget som redan är valt ändrar inget, så att en dragen ruta är kvar", () => {
    const start = clip("split", 0.395, [0.3, 0.3, 0.2, 0.3]);
    expect(withMode(start, "split")).toBe(start);
  });

  it("en mall i split har varken ruta eller bakgrund: klippets egna behålls, annars fyller servern i dem", () => {
    const old: Layout = { mode: "split", webcam: null, game: [0, 0, 0.5, 0.7], split: 0.4, background: "z.mp4" };
    const use = (r: Recipe) => withLayout(r, templateLayout(r, old)).layout;
    const other = use(clip("stacked", 0.6, [0.1, 0.1, 0.4, 0.7]));
    expect([other.mode, other.game, other.background ?? null]).toEqual(["split", null, null]);
    const mine = clip("split", 0.395, [0.3, 0.3, 0.2, 0.3]);
    mine.layout.background = "b.mp4";
    expect([use(mine).game, use(mine).background]).toEqual([[0.3, 0.3, 0.2, 0.3], "b.mp4"]);
    const stacked: Layout = { ...old, mode: "stacked" };
    expect(templateLayout(mine, stacked)).toEqual(stacked);
  });

  it("byte från split ger lägets förval bara när undertexten står i splits förval", () => {
    const split = clip("split", 0.395, null, {}, "ett-ord");
    expect(spot(withMode(split, "square"))).toEqual(["ord-for-ord", 3, 0.5]);
    expect(spot(withMode(split, "stacked"))).toEqual(["box", 3, 0.6]);
    expect(spot(withMode(split, "fit"))).toEqual(["box", 3, 0.75]);
    expect(spot(withMode(clip("split", 0.3, null, {}, "ett-ord"), "square"))).toEqual(["ett-ord", 1, 0.3]);
    expect(cap(withMode(clip("split", 0.395, null, own, "ett-ord"), "square")).style).toEqual(own.style);
  });

  it("utan mallen ett-ord på servern flyttas bara höjden", () => {
    const next = changeMode(clip("square", 0.5, null, {}, "ord-for-ord"), "split", { presets: presets.slice(0, 3), hook: HOOK });
    expect(spot(next)).toEqual(["ord-for-ord", 3, 0.395]);
  });

  it("förvalet per läge är samma som _caption_spot på servern", () => {
    const home = (mode: Layout["mode"]) => captionHome({ mode, webcam: null, game: null, split: 0.4 });
    expect(home("split")).toEqual([["ett-ord", 0.395]]);
    expect(home("square")).toEqual([["ord-for-ord", 0.5]]);
    expect(home("stacked")).toEqual([["box", 0.6], ["vit-klassisk", 0.75]]);
    expect(home("center")).toEqual([["box", 0.75], ["vit-klassisk", 0.75]]);
  });

  it("in i split ger den förvalda rutan (null), ut ur split den förvalda rutan i det nya lägets form", () => {
    const start = clip("stacked", 0.6, [0.1, 0.1, 0.4, 0.7]);
    const split = withMode(start, "split");
    expect(split.layout.game).toBeNull();
    expect(withMode(clip("stacked", 0.6), "split").layout.game).toBeNull();
    // Aldrig null på vägen ut: servern drar ut bilden när stacked saknar ruta.
    expect(shape(withMode(split, "stacked").layout.game!)).toBeCloseTo(panelAspect("game", 0.4), 6);
    expect(shape(withMode(split, "zoom").layout.game!)).toBeCloseTo(9 / 16, 6);
    expect(start.layout.game).toEqual([0.1, 0.1, 0.4, 0.7]);
  });

  it("rutan krymper inte när läget byts fram och tillbaka, och en dragen ruta i split följer inte med ut", () => {
    let now = withMode(clip("split", 0.395, [0.3, 0.3, 0.2, 0.1]), "stacked");
    const first = now.layout.game;
    for (let i = 0; i < 3; i++) {
      now = withMode(now, "split");
      expect(now.layout.game).toBeNull();
      now = withMode(now, "stacked");
      expect(now.layout.game).toEqual(first);
    }
  });

  it("en vald bakgrund följer med när läget byts fram och tillbaka", () => {
    const start = clip("split", 0.395);
    start.layout.background = "b.mp4";
    expect(withMode(withMode(start, "square"), "split").layout.background).toBe("b.mp4");
  });

  it("en mall utan bakgrund tar inte bort klippets bakgrund, en mall med egen byter den", () => {
    const start = clip("split", 0.395);
    start.layout.background = "b.mp4";
    const template: Layout = { mode: "split", webcam: null, game: null, split: 0.4 };
    expect(withLayout(start, { ...template, background: null }).layout.background).toBe("b.mp4");
    expect(withLayout(start, { ...template, background: "c.mp4" }).layout.background).toBe("c.mp4");
  });

  it("ett färdigt 9:16-klipp byter inte läge in i eller ut ur split med en mall", () => {
    const raw = (mode: Layout["mode"], y: number) => {
      const r = clip(mode, y);
      return { ...r, source: { ...r.source, kind: "raw" } } as Recipe;
    };
    const to = (mode: Layout["mode"]): Layout => ({ mode, webcam: null, game: null, split: 0.4 });
    const into = withLayout(raw("center", 0.75), to("split"));
    expect([into.layout.mode, y(into)]).toEqual(["center", 0.75]);
    const out = withLayout(raw("split", 0.395), to("stacked"));
    expect([out.layout.mode, y(out)]).toEqual(["split", 0.395]);
    expect(withLayout(raw("center", 0.75), to("square")).layout.mode).toBe("square");
    // Bakgrunden i en mall för ett annat läge är en rest och byter inte klippets val.
    const chosen = raw("split", 0.395);
    chosen.layout.background = "b.mp4";
    expect(withLayout(chosen, { ...to("square"), background: "c.mp4" }).layout.background).toBe("b.mp4");
  });

  describe("zoomens nyckelbilder vid byte av läge", () => {
    const keyed = (mode: Layout["mode"], keyframes: Layout["keyframes"], game: Box | null = null) => {
      const r = clip(mode, 0.3, game);
      return { ...r, layout: { ...r.layout, keyframes } };
    };
    const at = (r: Recipe) => r.layout.keyframes!.map((k) => [k.x, k.y].map((v) => Math.round(v! * 1e4) / 1e4));

    it("pekar på samma plats i källan: källans mitt är mitten av den förvalda rutan i split", () => {
      const key = [{ t: 0, zoom: 2, x: 0.5, y: 0.5 }];
      for (const mode of ["center", "face", "square", "fit"] as const) expect(at(withMode(keyed(mode, key), "split"))).toEqual([[0.5, 0.5]]);
      // square: x 0.25 är källans px 420 + 270 = 690, och rutan börjar på 352,5 och är 1215 bred.
      expect(at(withMode(keyed("square", [{ t: 0, zoom: 2, x: 0.25, y: 0.5 }]), "split"))).toEqual([[0.2778, 0.5]]);
    });

    it("stacked och webcam: under kameran räknas spelrutan, ovanför kamerarutan", () => {
      const key = [{ t: 0, zoom: 2, x: 0.5, y: 0.7 }, { t: 1, zoom: 2, x: 0.5, y: 0.2 }];
      const start = keyed("stacked", key, [0.2, 0, 0.6, 1]);
      start.layout.webcam = [0.4, 0.5, 0.2, 0.2];
      // Spelrutans mitt är källans (0.5, 0.5), kamerarutans mitt är (0.5, 0.6), och rutan i split har hela höjden.
      expect(at(withMode(start, "split"))).toEqual([[0.5, 0.5], [0.5, 0.6]]);
    });

    it("fram och tillbaka ger samma plats, och det som saknar x och y räknas från mitten", () => {
      const start = keyed("square", [{ t: 0, zoom: 1.5, x: 0.4, y: 0.45, ease: "in" }, { t: 2, zoom: 2 }]);
      const back = withMode(withMode(start, "split"), "square");
      expect(at(back)).toEqual([[0.4, 0.45], [0.5, 0.5]]);
      expect(back.layout.keyframes![0]).toMatchObject({ t: 0, zoom: 1.5, ease: "in" });
    });

    it("en plats utanför det nya lägets bild hamnar på kanten, och byten mellan gamla lägen rör inget", () => {
      const key = [{ t: 0, zoom: 2, x: 0.5, y: 0.05 }];
      expect(at(withMode(keyed("fit", key), "split"))).toEqual([[0.5, 0]]);
      expect(withMode(keyed("fit", key), "square").layout.keyframes).toBe(key);
    });
  });

  describe("effekterna vid byte av läge", () => {
    // Zoomens fasta punkt per läge, som _spot i campaign/effekter.py.
    const ANCHORS = { split: 0.5, stacked: 0.4, square: 420 / 1920, zoom: 416 / 1920, center: 0.5 };
    const keyY = (anchor: number, zoom: number) => Math.round((anchor + (0.5 - anchor) / zoom) * 1e6) / 1e6;
    const fx = (t: number, zoom: number, x = 0.5) => ({ t, zoom, x, y: keyY(ANCHORS.square, zoom), ease: "out" as const, fx: true as const });
    const old = (t: number, zoom: number) => ({ t, zoom, x: 0.500001, y: keyY(ANCHORS.square, zoom), ease: "in-out" as const });
    const mine = [{ t: 20, zoom: 1, x: 0.5, y: 0.5 }, { t: 21, zoom: 1.5, x: 0.4, y: 0.45 }, { t: 22, zoom: 1, x: 0.5, y: 0.5 }];
    const keys = [fx(1, 1), fx(2, 1.15, 0.56), fx(3, 1), old(5, 1), old(6, 1.14), old(7, 1), ...mine];
    const start = () => {
      const r = clip("square", 0.5);
      return { ...r, layout: { ...r.layout, keyframes: keys } } as Recipe;
    };
    const effects = (r: Recipe) => r.layout.keyframes!.slice(0, 6);

    it("in i och ut ur split behåller x, som är märket, och den fasta punkten står still", () => {
      const split = withMode(start(), "split");
      for (const [mode, anchor] of Object.entries(ANCHORS)) {
        const next = withMode(split, mode as Layout["mode"]);
        expect(effects(next)).toEqual(keys.slice(0, 6).map((k) => ({ ...k, y: keyY(anchor, k.zoom) })));
        expect(hasEffects(next)).toBe(true);
      }
    });

    it("fram och tillbaka ger samma plats, och det som saknar x och y räknas från mitten", () => {
      const start = keyed("square", [{ t: 0, zoom: 1.5, x: 0.4, y: 0.45, ease: "in" }, { t: 2, zoom: 2 }]);
      const back = withMode(withMode(start, "split"), "square");
      expect(at(back)).toEqual([[0.4, 0.45], [0.5, 0.5]]);
      expect(back.layout.keyframes![0]).toMatchObject({ t: 0, zoom: 1.5, ease: "in" });
    });

    it("en plats utanför det nya lägets bild hamnar på kanten, och byten mellan gamla lägen rör inget", () => {
      const key = [{ t: 0, zoom: 2, x: 0.5, y: 0.05 }];
      expect(at(withMode(keyed("fit", key), "split"))).toEqual([[0.5, 0]]);
      expect(withMode(keyed("fit", key), "square").layout.keyframes).toBe(key);
    });
  });

  describe("effekterna vid byte av läge", () => {
    // Zoomens fasta punkt per läge, som _spot i campaign/effekter.py.
    const ANCHORS = { split: 0.5, stacked: 0.4, square: 420 / 1920, zoom: 416 / 1920, center: 0.5 };
    const keyY = (anchor: number, zoom: number) => Math.round((anchor + (0.5 - anchor) / zoom) * 1e6) / 1e6;
    const fx = (t: number, zoom: number, x = 0.5) => ({ t, zoom, x, y: keyY(ANCHORS.square, zoom), ease: "out" as const, fx: true as const });
    const old = (t: number, zoom: number) => ({ t, zoom, x: 0.500001, y: keyY(ANCHORS.square, zoom), ease: "in-out" as const });
    const mine = [{ t: 20, zoom: 1, x: 0.5, y: 0.5 }, { t: 21, zoom: 1.5, x: 0.4, y: 0.45 }, { t: 22, zoom: 1, x: 0.5, y: 0.5 }];
    const keys = [fx(1, 1), fx(2, 1.15, 0.56), fx(3, 1), old(5, 1), old(6, 1.14), old(7, 1), ...mine];
    const start = () => {
      const r = clip("square", 0.5);
      return { ...r, layout: { ...r.layout, keyframes: keys } } as Recipe;
    };
    const effects = (r: Recipe) => r.layout.keyframes!.slice(0, 6);

    it("behåller x, som är märket, och den nya bildens fasta punkt står still", () => {
      for (const [mode, anchor] of Object.entries(ANCHORS)) {
        const next = withMode(start(), mode as Layout["mode"]);
        expect(effects(next)).toEqual(keys.slice(0, 6).map((k) => ({ ...k, y: keyY(anchor, k.zoom) })));
        expect(hasEffects(next)).toBe(true);
      }
    });

    it("fram och tillbaka ger samma effekter, och Robins egna nyckelbilder pekar på samma plats", () => {
      const back = withMode(withMode(start(), "split"), "square").layout.keyframes!;
      expect(back.slice(0, 6)).toEqual(keys.slice(0, 6));
      expect(back.slice(6).map((k) => [k.t, k.zoom])).toEqual(mine.map((k) => [k.t, k.zoom]));
      expect(back[7].x).toBeCloseTo(0.4, 6);
      expect(back[7].y).toBeCloseTo(0.45, 6);
    });

    it("säger till när ett ord hamnar på rubriken eller utanför klippets bild i det nya läget", () => {
      const word = (y: number) => ({ id: "fx1", type: "text", text: "$80K", start: 1, end: 2, group: "effects", transform: { x: 0.3, y, scale: 1, rotate: 0 }, style: { font: "Montserrat", size: 0.065 } });
      const on = (mode: Layout["mode"], y: number) => {
        const r = clip(mode, 0.75);
        const headline = { id: "rubrik", type: "text", role: "headline", text: "x" };
        return effectsMoved({ ...r, source: { ...r.source, in: 0, out: 30, fps: 30 }, cuts: [], tracks: [cap(r), headline, word(y)] } as unknown as Recipe);
      };
      expect([on("split", 0.48), on("split", 0.63), on("split", 0.3)]).toEqual([true, true, false]);
      expect([on("center", 0.2), on("center", 0.63), on("stacked", 0.3), on("stacked", 0.48)]).toEqual([true, false, true, false]);
    });
  });

  it("byte mellan två gamla lägen ändrar bara läget", () => {
    const start = clip("stacked", 0.6, [0.2, 0, 0.5, 0.95]);
    expect(withMode(start, "zoom")).toEqual({ ...start, layout: { ...start.layout, mode: "zoom" } });
  });

  it("bakgrunden går på klippets tid, börjar om och hoppar inte vid varvet", () => {
    expect(loopTime(3, 10)).toBe(3);
    expect(loopTime(23, 10)).toBe(3);
    expect(loopTime(3, 0)).toBe(0);
    expect(loopDrift(9.95, 0.05, 10)).toBeCloseTo(0.1, 6);
    expect(loopDrift(2, 7, 10)).toBe(5);
  });

  it("vald bakgrund, annars den första i biblioteket", () => {
    const files = [{ file: "a.mp4" }, { file: "b.mp4" }] as BackgroundFile[];
    expect(chosenBackground(files, "b.mp4")?.file).toBe("b.mp4");
    expect(chosenBackground(files, null)?.file).toBe("a.mp4");
    expect(chosenBackground(files, "borta.mp4")?.file).toBe("a.mp4");
    expect(chosenBackground([], null)).toBeUndefined();
  });
});
