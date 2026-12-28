import { afterEach, describe, expect, it, vi } from "vitest";

import { clipEffects } from "../../lib/api";
import { cutWords, historyReducer, newHistory, removeFillers, shortenPauses, type Recipe } from "../../lib/recipe";
import { moveIn } from "./editorMath";
import { effectMoments, effectsMoved, effectStep, hasEffects, hasOwnZoom, isEffectSound, ownZoom, withTemplateLayout, templateLayout } from "./effects";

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
    const own = { ...fresh, layout: { ...fresh.layout, keyframes: ownZoom(fresh.layout.keyframes!) } };
    expect([fresh, own, withFx, recipe([], { layout: own.layout })].map(hasOwnZoom)).toEqual([false, true, false, false]);
  });

  it("säger inget när Robins nyckelbilder inte zoomar in", () => {
    const key = (t: number, zoom?: number) => ({ t, zoom, x: 0.3, y: 0.5, ease: "linear" });
    const own = (...keyframes: object[]) => hasOwnZoom({ ...withFx, layout: { mode: "fit", keyframes } } as unknown as Recipe);
    expect([own(key(1, 1)), own(key(1), key(2, 1)), own(key(1, 1), key(2, 1.05))]).toEqual([false, false, true]);
  });
});

describe("ownZoom", () => {
  it("gör hela zoomen till Robins egen när en nyckelbild ändras", () => {
    const key = (t: number, zoom: number, x = 0.500001) => ({ t, zoom, x, y: 0.5, ease: "in-out" as const });
    const list = ownZoom([key(1, 1), key(1.25, 1.3), key(2, 1.14), key(3, 1), key(5, 2, 0.3)]);
    expect(list.map((k) => k.x)).toEqual([0.5, 0.5, 0.5, 0.5, 0.3]);
    expect(list.map((k) => k.zoom)).toEqual([1, 1.3, 1.14, 1, 2]);
    expect(hasEffects(recipe([], { layout: { mode: "fit", keyframes: list } }))).toBe(false);
  });
});

describe("layouten i en mall", () => {
  const keyframes = [{ t: 1, zoom: 1.14, x: 0.500001, y: 0.5, ease: "in-out" as const }];
  const box: [number, number, number, number] = [0, 0, 1, 1];
  const layout = { mode: "stacked" as const, webcam: box, game: null, split: 0.4 };

  it("sparas utan nyckelbilder, som servern nekar", () => {
    expect(templateLayout({ ...layout, keyframes })).toEqual(layout);
  });

  it("behåller klippets nyckelbilder när mallen används", () => {
    const zoomed = recipe([], { layout: { mode: "fit", webcam: null, game: null, split: 0.3, keyframes } });
    expect(withTemplateLayout(zoomed, layout).layout).toEqual({ ...layout, keyframes });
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
    expect(await clipEffects(7, sent, true)).toEqual(answer);
    const [url, init] = spy.mock.calls[0] as unknown as [string, RequestInit];
    expect([url, init.method, JSON.parse(String(init.body))]).toEqual(["/api/campaign/clips/7/edit/effects", "POST", { recipe: sent, remove: true }]);
  });
});
