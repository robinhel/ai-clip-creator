import { afterEach, describe, expect, it, vi } from "vitest";

import { clipEffects } from "@/lib/api";
import { historyReducer, newHistory, type Recipe } from "@/lib/recipe";
import { effectMoments, effectStep, hasEffects } from "./effects";

const word = (text: string, start: number, end = start + 0.3) => ({ text, start, end });
const sfx = (id: string, file: string, start: number, group: string | undefined = "effects") => ({ id, type: "sfx", src: `_effekter/${file}`, start, volume: 0.5, group });
const words = [word("he", 1), word("lost", 1.4), word("three", 10), word("thousand", 10.4), word("dollars.", 10.8), word("Wow", 11.2)];

const recipe = (tracks: unknown[] = [], extra: object = {}) =>
  ({ version: 3, rendered_version: null, source: { in: 100, out: 130 }, layout: { mode: "fit" }, cuts: [], tracks: [{ id: "c", type: "captions", words }, ...tracks], ...extra }) as unknown as Recipe;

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

  it("ger en tom lista utan effekter", () => {
    expect(effectMoments(recipe())).toEqual([]);
    expect([hasEffects(recipe()), hasEffects(withFx)]).toEqual([false, true]);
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
