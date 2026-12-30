import { afterEach, describe, expect, it, vi } from "vitest";
import { suggestionText } from "../components/learning/checkText";
import { demoFetch, resetDemo } from "./demo";
import { type Suggestion, suggestionsApi } from "./suggestionsApi";
import type { CampaignLearning, ProfileChanges } from "./types";

const change = (key: string, old_value: unknown, new_value: unknown) => ({ key, old_value, new_value });

describe("suggestionText", () => {
  it("skriver längden som från och till", () => {
    const changes = [change("clip.max_seconds", 15, 37), change("clip.min_seconds", 8, 17)]; // servern kan ha max först
    expect(suggestionText({ field: "length", changes })).toEqual({ label: "Clip length", from: "8-15 s", to: "17-37 s" });
  });

  it("säger vilken längd det gäller när bara en ändras", () => {
    expect(suggestionText({ field: "length", changes: [change("clip.max_seconds", 45, 35)] })).toEqual({ label: "Longest clip", from: "45 s", to: "35 s" });
    expect(suggestionText({ field: "length", changes: [change("clip.min_seconds", 8, 15)] })).toEqual({ label: "Shortest clip", from: "8 s", to: "15 s" });
  });

  it("skriver cold open som på och av, och stilen som den heter", () => {
    expect(suggestionText({ field: "cold_open", changes: [change("edit.cold_open", true, false)] })).toEqual({ label: "Cold open", from: "on", to: "off" });
    expect(suggestionText({ field: "hook_style", changes: [change("on_screen_text.hook_style", "sans", "serif")] })).toEqual({ label: "Hook style", from: "sans", to: "serif" });
  });
});

describe("suggestionsApi", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("skickar fältet och värdena som visades", async () => {
    const spy = vi.fn(async () => new Response(JSON.stringify({ changed: 2, message: "Saved." })));
    vi.stubGlobal("fetch", spy);
    expect(await suggestionsApi.use("tjr", { field: "length", changes: [change("clip.max_seconds", 45, 35)] })).toEqual({ changed: 2, message: "Saved." });
    const [url, init] = spy.mock.calls[0] as unknown as [string, RequestInit];
    expect([url, init.method, init.body]).toEqual(["/api/campaign/profiles/tjr/learning/suggestions", "POST", '{"field":"length","changes":[{"key":"clip.max_seconds","old_value":45,"new_value":35}]}']);
  });
});

describe("demoläget", () => {
  afterEach(resetDemo);

  const suggestions = async (): Promise<Suggestion[]> =>
    (await demoFetch<CampaignLearning>("/campaign/profiles/nova_plays/learning")).suggestions ?? [];

  it("använder förslaget i minnet, och visar det bland ändringarna", async () => {
    const changes = () => demoFetch<ProfileChanges>("/campaign/profiles/nova_plays/changes");
    const before = (await changes()).changes.length;
    const [suggestion] = await suggestions();
    const use = () =>
      demoFetch<{ changed: number }>("/campaign/profiles/nova_plays/learning/suggestions", { method: "POST", body: JSON.stringify({ field: suggestion.field }) });
    expect(await use()).toMatchObject({ changed: 2 });
    expect(await suggestions()).toEqual([]);
    expect((await changes()).changes).toHaveLength(before + 2);
    await expect(use()).rejects.toThrow("suggestion");
  });
});
