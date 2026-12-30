import { afterEach, describe, expect, it, vi } from "vitest";

import { clipEffects } from "../../lib/api";
import { cutWords, historyReducer, newHistory, normalizeCuts, removeFillers, shortenPauses, type Recipe, type SfxTrack, type TextTrack } from "../../lib/recipe";
import { dragIn, moveIn, placeAt, splitTrack, updateTrack } from "./editorMath";
import { effectCount, effectKind, effectMoments, effectsMoved, effectStep, hasEffects, hasOwnZoom, isEffectSound, levelOf, ownCut, ownZoom, withKeyword, withWordStyle, layoutToSave } from "./effects";
import { templateLayout } from "./layoutChange";

const word = (text: string, start: number, end = start + 0.3) => ({ text, start, end });
const sfx = (id: string, file: string, start: number, group: string | undefined = "effects") => ({ id, type: "sfx", src: `_effekter/${file}`, start, volume: 0.5, group });
const words = [word("he", 1), word("lost", 1.4), word("three", 10), word("thousand", 10.4), word("dollars.", 10.8), word("Wow", 11.2)];

const recipe = (tracks: unknown[] = [], extra: object = {}) =>
  ({ version: 3, rendered_version: null, source: { in: 100, out: 130, fps: 30 }, layout: { mode: "fit" }, cuts: [], tracks: [{ id: "c", type: "captions", words }, ...tracks], ...extra }) as unknown as Recipe;

const withFx = recipe([sfx("fx1", "riser-1.wav", 8.2), sfx("fx2", "small-1.wav", 10.1)]);

describe("effectMoments", () => {
  it("tar tiden ur smällens spår och orden ur undertexten, till meningens slut", () => {
    expect(effectMoments(withFx)).toEqual([{ id: "fx2", t: 10.1, text: "three thousand dollars." }]);
  });

  it("sorterar i tid och hoppar över Robins egna ljudeffekter", () => {
    const r = recipe([sfx("fx4", "small-2.wav", 10), sfx("fx2", "small-1.wav", 1), { ...sfx("s1", "small-1.wav", 5), group: undefined }]);
    expect(effectMoments(r).map((m) => [m.id, m.text])).toEqual([
      ["fx2", "he lost"],
      ["fx4", "three thousand dollars."],
    ]);
  });

  it("visar inte strukna ord, och ger tom text långt från ord", () => {
    const r = recipe([sfx("fx1", "small-1.wav", 10), sfx("fx2", "small-1.wav", 25)], { cuts: [{ start: 9.9, end: 10.35, why: "ord" }] });
    expect(effectMoments(r).map((m) => m.text)).toEqual(["thousand dollars.", ""]);
  });

  it("utan ljud: ett ögonblick per zoom, och Robins egna nyckelbilder räknas inte", () => {
    const key = (t: number, zoom: number, x = 0.500001) => ({ t, zoom, x, y: 0.5, ease: "in-out" });
    const zoomed = (keyframes: object[]) => recipe([], { layout: { mode: "fit", keyframes } });
    const r = zoomed([key(0.75, 1), key(1, 1.14), key(1.9, 1.14), key(2.6, 1), key(9.75, 1), key(10, 1.14), key(10.9, 1.14), key(11.6, 1)]);
    expect(effectMoments(r).map((m) => [m.t, m.text])).toEqual([
      [1, "he lost"],
      [10, "three thousand dollars."],
    ]);
    expect(hasEffects(r)).toBe(true);
    expect(hasEffects(zoomed([key(1, 1.3, 0.5)]))).toBe(false);
  });

  it("slutar vid kommat efter frasen, men inte efter ett utrop", () => {
    const said = (list: [string, number][]) => effectMoments(recipe([sfx("fx1", "small-1.wav", 5)], { tracks: [{ id: "c", type: "captions", words: list.map(([text, start]) => word(text, start)) }, sfx("fx1", "small-1.wav", 5)] }))[0].text;
    expect(said([["eighty", 5], ["thousand", 5.4], ["dollars,", 5.8], ["but", 6.2]])).toBe("eighty thousand dollars");
    expect(said([["$80,000,", 5], ["but", 5.4]])).toBe("$80,000");
    expect(said([["Oh,", 5], ["my", 5.4], ["God!", 5.8], ["He", 6.2]])).toBe("Oh, my God!");
  });

  it("utan ljud och med en klippning strax före ordet: ordet där zoomen börjar", () => {
    const key = (t: number, zoom: number) => ({ t, zoom, x: 0.500001, y: 0.5, ease: "in-out" });
    const layout = { mode: "fit", keyframes: [key(9.9, 1), key(10.15, 1.14), key(10.9, 1.14), key(11.6, 1)] };
    const said = [word("lost", 1.4), word("What?", 9.95, 10.1), word("Three", 10.14)];
    const r = recipe([], { layout, cuts: [{ start: 5, end: 9.9, why: "paus" }], tracks: [{ id: "c", type: "captions", words: said }] });
    expect(effectMoments(r).map((m) => [m.t, m.text])).toEqual([[9.95, "What?"]]);
  });

  it("ger en tom lista utan effekter", () => {
    expect(effectMoments(recipe())).toEqual([]);
    expect([hasEffects(recipe()), hasEffects(withFx)]).toEqual([false, true]);
  });
});

// Svaret från campaign/effekter.add: "eighty" börjar inne i en klippning, ett ehm är struket under risern och ett ord i
// utzoomningen.
const SAID = [word("he", 1), word("lost", 1.4, 1.7), word("then", 8, 8.3), word("uh", 8.8, 9), word("uh", 9.2, 9.5), word("eighty", 10, 10.4), word("thousand", 10.4, 10.8), word("dollars,", 10.8, 11.2), word("but", 11.25, 11.5), word("he", 11.6, 11.8), word("left.", 20)];
const zoomKey = (t: number, zoom: number) => ({ t, ease: "in-out", zoom, x: 0.500001, y: 0.5 });
const fresh = recipe([], {
  layout: { mode: "fit", keyframes: [zoomKey(10.1, 1), zoomKey(10.35, 1.14), zoomKey(11, 1.14), zoomKey(11.267, 1.086667), zoomKey(11.5, 1.086667), zoomKey(11.933, 1)] },
  cuts: [
    { start: 9.2, end: 9.5, why: "utfyllnad" },
    { start: 9.62, end: 10.1, why: "paus" },
    { start: 11.25, end: 11.5, why: "ord" },
  ],
  tracks: [{ id: "c", type: "captions", words: SAID }, sfx("fx1", "riser-long.wav", 7.533), sfx("fx2", "small-deep.wav", 10)],
});
const change = (r: Recipe, id: string, start: number): Recipe => ({ ...r, tracks: r.tracks.map((tr) => (tr.id === id ? { ...tr, start } : tr)) as Recipe["tracks"] });
const strike = (r: Recipe, text: string) => cutWords(r, [SAID.findLastIndex((w) => w.text === text)]);

describe("effectsMoved", () => {
  it("nyss uppdaterade effekter ligger rätt, också nära klippningar och när starten dras", () => {
    expect(effectsMoved(fresh)).toBe(false);
    expect(effectsMoved(recipe())).toBe(false);
    expect(effectsMoved(moveIn(fresh, 102.5))).toBe(false);
  });

  it("nyss uppdaterad zoom vid klippningar på halva bildrutor (25 fps), nyckelbilder från effekter._keyframes", () => {
    const keyframes = [zoomKey(9.92, 1), zoomKey(10.08, 1.0896), zoomKey(10.32, 1.0896), zoomKey(10.41, 1.14), zoomKey(11.14, 1.14), zoomKey(11.84, 1)];
    const cuts = [{ start: 9.5, end: 9.94, why: "paus" }, { start: 10.06, end: 10.3, why: "paus" }];
    expect(effectsMoved(recipe([], { source: { in: 100, out: 130, fps: 25 }, layout: { mode: "fit", keyframes }, cuts }))).toBe(false);
  });

  it("en klippning under risern: den slutar efter att smällen har börjat", () => {
    expect(effectsMoved(removeFillers(fresh))).toBe(true);
    expect(effectsMoved(shortenPauses(fresh))).toBe(true);
    expect(effectsMoved(strike(fresh, "uh"))).toBe(false); // redan struket
    expect(effectsMoved(strike(fresh, "then"))).toBe(true);
  });

  it("en klippning före eller långt efter effekterna gör ingenting", () => {
    expect(effectsMoved(strike(fresh, "lost"))).toBe(false);
    expect(effectsMoved(strike(fresh, "left."))).toBe(false);
  });

  it("smällens ord är struket", () => {
    const alone = { ...fresh, tracks: fresh.tracks.filter((tr) => tr.id !== "fx1") };
    expect(effectsMoved(alone)).toBe(false);
    expect(effectsMoved(strike(alone, "eighty"))).toBe(true);
  });

  it("en klippning i zoomens in- eller utsvängning, men inte medan den håller", () => {
    const silent = { ...fresh, tracks: fresh.tracks.slice(0, 1) };
    const cut = (start: number, end: number): Recipe => ({ ...silent, cuts: [...silent.cuts, { start, end, why: "hand" }] });
    expect(effectsMoved(silent)).toBe(false);
    expect(effectsMoved(cut(10.15, 10.3))).toBe(true);
    expect(effectsMoved(cut(10.5, 10.8))).toBe(false);
    expect(effectsMoved(cut(11.55, 11.8))).toBe(true);
  });

  it("Robin har dragit ett ljud utan att klippa", () => {
    const plain = recipe([sfx("fx1", "riser-long.wav", 8.2), sfx("fx2", "small-deep.wav", 10)]);
    for (const [id, start] of [["fx1", 7], ["fx1", 9], ["fx2", 9.2], ["fx2", 12]] as const) expect(effectsMoved(change(plain, id, start))).toBe(false);
  });

  it("en riser vars smäll är borttagen hör inte ihop med nästa smäll", () => {
    const r = recipe([sfx("fx1", "riser-long.wav", 3), sfx("fx4", "small-deep.wav", 20)], { cuts: [{ start: 12, end: 13, why: "hand" }] });
    expect(effectsMoved(r)).toBe(false);
  });
});

describe("hasOwnZoom", () => {
  it("säger till när ljuden är effekternas men zoomen är Robins", () => {
    const own = { ...fresh, layout: { ...fresh.layout, keyframes: ownZoom(fresh.layout.keyframes!, fresh.layout.keyframes!.slice(1)) } };
    expect([fresh, own, withFx, recipe([], { layout: own.layout })].map(hasOwnZoom)).toEqual([false, true, false, false]);
  });

  it("säger inget när Robins nyckelbilder inte zoomar in", () => {
    const key = (t: number, zoom?: number) => ({ t, zoom, x: 0.3, y: 0.5, ease: "linear" });
    const own = (...keyframes: object[]) => hasOwnZoom({ ...withFx, layout: { mode: "fit", keyframes } } as unknown as Recipe);
    expect([own(key(1, 1)), own(key(1), key(2, 1)), own(key(1, 1), key(2, 1.05))]).toEqual([false, false, true]);
  });
});

describe("ownZoom", () => {
  const old = (t: number, zoom: number) => ({ t, zoom, x: 0.500001, y: 0.5, ease: "in-out" as const });
  const fx = (t: number, zoom: number, x = 0.5) => ({ t, zoom, x, y: 0.5, ease: "out" as const, fx: true as const });
  // Tre rörelser: 1-3, 5-7 (skakning) och 7-9, som börjar där den förra slutar.
  const list = [fx(1, 1), fx(2, 1.2), fx(3, 1), fx(5, 1), fx(6, 1.1, 0.52), fx(7, 1), fx(8, 1.3), fx(9, 1)];
  const marked = (keys: { t: number; fx?: true }[]) => keys.filter((k) => k.fx).map((k) => k.t);

  it("en ändrad nyckelbild: bara rörelsen den ligger i blir Robins", () => {
    const next = ownZoom(list, list.map((k) => (k.t === 2 ? { ...k, zoom: 1.5 } : k)));
    expect(marked(next)).toEqual([5, 6, 7, 8, 9]);
    expect(next[1]).toEqual({ t: 2, zoom: 1.5, x: 0.5, y: 0.5, ease: "out" });
  });

  it("en ändrad rörelse behåller nyckelbilden där den slutar, också när nästa börjar där", () => {
    expect(marked(ownZoom(list, list.filter((k) => k.t !== 6)))).toEqual([1, 2, 3, 8, 9]);
  });

  it("en ny nyckelbild: Robins egen, och rörelsen runt den också", () => {
    expect(marked(ownZoom(list, [...list, fx(4, 1.4)]))).toEqual([1, 2, 3, 5, 6, 7, 8, 9]);
    expect(marked(ownZoom(list, [...list, fx(1.5, 1.4)]))).toEqual([5, 6, 7, 8, 9]);
  });

  it("det gamla märket från etapp 1 tas bort på samma sätt", () => {
    const first = [old(1, 1), old(1.25, 1.3), old(2, 1), old(5, 1), old(6, 1.14), old(7, 1)];
    const next = ownZoom(first, first.map((k) => (k.t === 1.25 ? { ...k, zoom: 2 } : k)));
    expect(next.map((k) => k.x)).toEqual([0.5, 0.5, 0.5, 0.500001, 0.500001, 0.500001]);
  });

  it("samma nyckelbilder ändrar ingenting", () => {
    expect(ownZoom(list, list)).toEqual(list);
  });
});

// Nivån full: allt som kontraktet märker.
const pop = (id: string, text: string, start: number) => ({ id, type: "text", text, start, end: start + 0.8, group: "effects", animation: { in: "pop", out: "none", duration: 0.2 } });
const big = (t: number, zoom: number) => ({ t, zoom, x: 0.5, y: 0, ease: "out", fx: true });
const full = (tracks: unknown[] = [], extra: object = {}) => recipe(tracks, { effects_level: "full", ...extra });

describe("märkena i etapp 2", () => {
  const styled = [{ ...word("he", 1), style: { color: "#FFD700", scale: 1.3, fx: true } }, word("lost", 1.4)];
  const only = {
    ord: recipe([], { tracks: [{ id: "c", type: "captions", words: styled }] }),
    text: recipe([pop("fx1", "$80K", 2)]),
    zoom: recipe([], { layout: { mode: "fit", keyframes: [big(1, 1.1)] } }),
    klippning: recipe([], { cuts: [{ start: 1, end: 2, why: "ord", transition: "flash", fx: true }] }),
  };

  it("varje sort räknas som en effekt", () => {
    expect(Object.values(only).map(hasEffects)).toEqual([true, true, true, true]);
    expect(Object.values(only).map(effectCount)).toEqual([1, 1, 1, 1]);
  });

  it("ändrad färg eller storlek tar bort märket från ordet", () => {
    expect(withWordStyle(styled[0] as never, { scale: 2 }).style).toEqual({ color: "#FFD700", scale: 2 });
    expect(withWordStyle(word("a", 1), { color: "#FFFFFF" }).style).toEqual({ color: "#FFFFFF" });
  });

  it("ändrad övergång tar bort märket från klippningen", () => {
    expect(ownCut(only.klippning.cuts[0], "fade")).toEqual({ start: 1, end: 2, why: "ord", transition: "fade" });
  });

  it("normaliseringen av klippningar behåller fx och transition, också när en ny klippning rör vid den", () => {
    const [cut] = only.klippning.cuts;
    expect(normalizeCuts([cut, { start: 2, end: 2.5, why: "ord" }], 30)).toEqual([{ ...cut, end: 2.5 }]);
  });

  it("nivån i klippet: receptets, moments för gamla effekter och null utan effekter", () => {
    expect([full([sfx("a", "tick.wav", 1)]), withFx, recipe(), full()].map(levelOf)).toEqual(["full", "moments", null, null]);
  });

  it("det som börjar samtidigt räknas som en effekt", () => {
    const r = full([sfx("fx1", "pop-high.wav", 2), pop("fx2", "$80K", 2.05), sfx("fx3", "whoosh-fast.wav", 6)], { layout: { mode: "fit", keyframes: [big(2, 1), big(2.2, 1.1), big(3, 1), big(9, 1), big(10, 1.1)] } });
    expect(effectCount(r)).toBe(3);
  });

  it("hasOwnZoom säger till när bara någon rörelse är Robins", () => {
    const own = { t: 20, zoom: 1.4, x: 0.5, y: 0.5, ease: "linear" };
    expect(hasOwnZoom(full([], { layout: { mode: "fit", keyframes: [big(1, 1), big(2, 1.1), big(3, 1), own] } }))).toBe(true);
  });
});

describe("Robin ändrar ett av effekternas spår", () => {
  const r = full([sfx("fx1", "pop-low.wav", 2), { ...pop("fx2", "$80K", 2), transform: { x: 0.3, y: 0.3, scale: 1, rotate: 0 } }]);
  const groups = (x: Recipe) => x.tracks.slice(1).map((tr) => (tr as SfxTrack).group);

  it("spåret blir hans eget, och de andra är kvar som effekter", () => {
    expect(groups(updateTrack<SfxTrack>(r, "fx1", (tr) => ({ ...tr, volume: 0.1 })))).toEqual([undefined, "effects"]);
    expect(groups(updateTrack<TextTrack>(r, "fx2", (tr) => ({ ...tr, text: "$90K" })))).toEqual(["effects", undefined]);
    expect(groups(placeAt(r, "fx2", { x: 0.6 }, 2))).toEqual(["effects", undefined]);
    expect(splitTrack(r.tracks[2] as TextTrack, 2.4, 30, "t9")!.map((tr) => tr.group)).toEqual([undefined, undefined]);
  });

  it("utan ändring behåller det märket, och starten av klippet är ingen ändring av spåret", () => {
    expect(updateTrack<SfxTrack>(r, "fx1", (tr) => ({ ...tr }))).toEqual(r);
    expect(groups(moveIn(r, 101))).toEqual(["effects", "effects"]);
  });

  it("montagets grupp rörs inte", () => {
    const montage = recipe([{ id: "b1", type: "media", src: "a.png", start: 0, end: 2, group: "montage" }]);
    expect(groups(updateTrack(montage, "b1", (tr) => ({ ...tr, start: 1 }) as typeof tr))).toEqual(["montage"]);
  });
});

describe("withKeyword", () => {
  it("ett effektord tappar effektens storlek, ett eget ord behåller sin", () => {
    expect(withKeyword({ ...word("a", 1), style: { color: "#FF0000", scale: 1.4, fx: true } }, "#FFD700").style).toEqual({ color: "#FFD700" });
    expect(withKeyword({ ...word("a", 1), style: { scale: 1.4 } }, "#FFD700").style).toEqual({ color: "#FFD700", scale: 1.4 });
  });
});

describe("när starten dras i nivån full", () => {
  it("allt ligger kvar i källan, och det som hamnar före början tas bort helt", () => {
    const styled = [{ ...word("he", 1), style: { fx: true, scale: 1.3 } }, { ...word("lost", 6), style: { fx: true, scale: 1.3 } }];
    const r = full([], {
      cold_open: null,
      layout: { mode: "fit", keyframes: [big(1, 1), big(2, 1.1), big(3, 1), big(3.5, 1.2), big(5, 1), big(8, 1), big(9, 1.1)] },
      cuts: [{ start: 7, end: 8, why: "paus", transition: "flash", fx: true }],
      tracks: [{ id: "c", type: "captions", words: styled }, sfx("fx1", "pop-low.wav", 1), sfx("fx2", "pop-low.wav", 6), pop("fx3", "NOW", 1.9), pop("fx4", "$80K", 6), { ...pop("t1", "min", 1.9), group: undefined }],
    });
    const next = moveIn(r, 102);
    expect(next.tracks.slice(1).map((tr) => [tr.id, (tr as { start: number }).start])).toEqual([["fx2", 4], ["fx4", 4], ["t1", 0]]);
    expect(next.layout.keyframes!.map((k) => k.t)).toEqual([1, 1.5, 3, 6, 7]);
    expect(next.cuts).toEqual([{ start: 5, end: 6, why: "paus", transition: "flash", fx: true }]);
    expect(next.effects_level).toBe("full");
    const rounded = (x: Recipe) => JSON.parse(JSON.stringify(x, (_, v) => (typeof v === "number" ? Math.round(v * 1e6) / 1e6 : v)));
    expect(rounded(moveIn(moveIn(r, 99), 100))).toEqual(rounded(r));
  });
});

describe("dragIn", () => {
  it("fram och tillbaka i samma drag tar inte bort effekter, och den sparade versionen följer med", () => {
    const r = full([sfx("fx1", "pop-low.wav", 1), sfx("fx2", "pop-low.wav", 6)], { cold_open: null });
    const ahead = { ...dragIn(r, r, 103), version: 8, rendered_version: 7 };
    expect(ahead.tracks).toHaveLength(2);
    expect(dragIn(r, ahead, 100)).toEqual({ ...r, version: 8, rendered_version: 7 });
  });
});

describe("effectsMoved i nivån full", () => {
  // En liten effekt på vart tredje ord i 30 s, och en stor smäll med riser vid 20.
  const said = Array.from({ length: 60 }, (_, i) => word(`w${i}`, i * 0.5, i * 0.5 + 0.4));
  const small = said.filter((_, i) => i % 3 === 0 && i !== 39).map((w, i) => (i % 2 ? pop(`p${i}`, "POP", w.start) : sfx(`p${i}`, "pop-high.wav", w.start)));
  // Bilden rycker med flit över klippningen vid 10.
  const keyframes = [big(9, 1), big(9.9, 1.2), big(10.5, 1.05), big(11, 1)];
  const r = full([], {
    layout: { mode: "fit", keyframes },
    cuts: [{ start: 9.95, end: 10.45, why: "paus" }],
    tracks: [{ id: "c", type: "captions", words: said }, ...small.filter((tr) => tr.start !== 10), sfx("r", "riser-medium.wav", 18.8), sfx("h", "small-deep.wav", 20)],
  });
  const strikeAt = (...at: number[]) => cutWords(r, at.map((t) => t * 2));

  it("nyss inlagda effekter ger ingen rad", () => {
    expect(effectsMoved(r)).toBe(false);
  });

  it("en eller två strukna små effekter ger ingen rad, tre gör det", () => {
    expect(effectsMoved(strikeAt(3))).toBe(false);
    expect(effectsMoved(strikeAt(3, 6))).toBe(false);
    expect(effectsMoved(strikeAt(3, 6, 12))).toBe(true);
  });

  it("ett ord med både text och ljud räknas en gång", () => {
    const twice = { ...r, tracks: [...r.tracks, pop("x1", "A", 3), sfx("x2", "pop-low.wav", 6)] } as Recipe;
    expect(effectsMoved(cutWords(twice, [6, 12]))).toBe(false);
  });

  it("den stora smällen eller dess riser ger raden direkt", () => {
    expect(effectsMoved(strikeAt(20))).toBe(true);
    expect(effectsMoved(strikeAt(19.5))).toBe(true);
  });
});

describe("Moments i nivån full", () => {
  it("visar bara de stora smällarna", () => {
    const r = full([sfx("a", "pop-high.wav", 1), sfx("b", "small-deep.wav", 10), sfx("c1", "thud.wav", 11)]);
    expect(effectMoments(r).map((m) => m.id)).toEqual(["b"]);
  });

  it("utan ljud: de tre största zoomarna, i tidsordning", () => {
    const keyframes = [1.1, 1.3, 1.05, 1.2, 1.4].flatMap((zoom, i) => [big(i * 3, 1), big(i * 3 + 1, zoom), big(i * 3 + 2, 1)]);
    expect(effectMoments(full([], { layout: { mode: "fit", keyframes } })).map((m) => m.t)).toEqual([4, 10, 13]);
  });
});

describe("effectKind", () => {
  it("ger sorten ur filnamnet, och null för Robins egna ljud", () => {
    const names = ["riser-long", "small-deep", "whoosh-soft", "pop-low", "tick", "ding", "thud"].map((n) => effectKind(`_effekter/${n}.wav`));
    expect(names).toEqual(["Riser", "Hit", "Whoosh", "Pop", "Tick", "Ding", "Thud"]);
    expect(effectKind("timmy/pop-song.mp3")).toBeNull();
  });
});

describe("layouten i en mall", () => {
  const keyframes = [{ t: 1, zoom: 1.14, x: 0.500001, y: 0.5, ease: "in-out" as const }];
  const box: [number, number, number, number] = [0, 0, 1, 1];
  const layout = { mode: "stacked" as const, webcam: box, game: null, split: 0.4 };

  it("sparas utan nyckelbilder, som servern nekar", () => {
    expect(layoutToSave({ ...layout, keyframes })).toEqual(layout);
  });

  it("behåller klippets nyckelbilder när mallen används", () => {
    const zoomed = recipe([], { layout: { mode: "fit", webcam: null, game: null, split: 0.3, keyframes } });
    expect(templateLayout(zoomed, layout)).toEqual({ ...layout, keyframes });
  });
});

describe("isEffectSound", () => {
  it("känner igen riser och smäll, som inte är musik", () => {
    expect([isEffectSound("_effekter/riser-1.wav"), isEffectSound("timmy/ton.wav")]).toEqual([true, false]);
  });
});

describe("effectStep", () => {
  const sent = recipe();

  it("kastar svaret när receptet ändrades under anropet", () => {
    expect(effectStep(sent, recipe([], { cuts: [{ start: 2, end: 3, why: "hand" }] }), withFx)).toBe("changed");
  });

  it("en autosparning under anropet är ingen ändring, och steget får den nya versionen", () => {
    const step = effectStep(sent, { ...sent, version: 4, rendered_version: 2 }, withFx);
    expect(step).toEqual({ ...withFx, version: 4, rendered_version: 2 });
  });

  it("samma recept tillbaka blir inget steg", () => {
    expect(effectStep(sent, sent, { ...sent })).toBe("same");
  });

  it("ett Undo tar bort allt (K9)", () => {
    const after = historyReducer(newHistory(sent), { type: "apply", recipe: effectStep(sent, sent, withFx) as Recipe });
    expect(after.present.tracks).toHaveLength(3);
    expect(historyReducer(after, { type: "undo" }).present).toEqual(sent);
  });
});

describe("clipEffects", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("skickar receptet och remove enligt kontraktet", async () => {
    const answer = { recipe: withFx, moments: [], note: null };
    const spy = vi.fn(async () => new Response(JSON.stringify(answer), { status: 200 }));
    vi.stubGlobal("fetch", spy);
    const sent = recipe();
    expect(await clipEffects(7, sent, "full", true)).toEqual(answer);
    const [url, init] = spy.mock.calls[0] as unknown as [string, RequestInit];
    expect([url, init.method, JSON.parse(String(init.body))]).toEqual(["/api/campaign/clips/7/edit/effects", "POST", { recipe: sent, level: "full", remove: true }]);
  });
});
