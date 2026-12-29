import { afterEach, describe, expect, it, vi } from "vitest";
import { api, applyTemplate, deleteTemplate, listEditing, listTemplates, suggestHeadlines } from "./api";

// Svaren är formen som campaign/editor_api.py ger.
describe("editorns API mot serverns svar", () => {
  afterEach(() => vi.unstubAllGlobals());

  function stubFetch(answer: unknown) {
    const spy = vi.fn(async () => new Response(JSON.stringify(answer), { status: 200 }));
    vi.stubGlobal("fetch", spy);
    return spy;
  }
  const call = (spy: ReturnType<typeof stubFetch>) => spy.mock.calls[0] as unknown as [string, RequestInit | undefined];

  const template = { id: 3, name: "Gul", part: { captions: { preset: "gul-aktiv" } } };

  it("listTemplates ger listan ur {templates}", async () => {
    const spy = stubFetch({ templates: [template] });
    expect(await listTemplates()).toEqual([template]);
    expect(call(spy)[0]).toBe("/api/campaign/edit/templates");
  });

  it("listTemplates ger en tom lista när det inte finns mallar", async () => {
    stubFetch({ templates: [] });
    expect(await listTemplates()).toEqual([]);
  });

  it("deleteTemplate och applyTemplate använder mallens id (ett tal)", async () => {
    let spy = stubFetch({ deleted: 3 });
    await deleteTemplate(3);
    expect([call(spy)[0], call(spy)[1]?.method]).toEqual(["/api/campaign/edit/templates/3", "DELETE"]);

    const answer = { applied: [1], skipped: [{ clip_id: 2, reason: "The clip is rendering." }] };
    spy = stubFetch(answer);
    expect(await applyTemplate(3, [1, 2])).toEqual(answer);
    const [url, init] = call(spy);
    expect([url, init?.method, JSON.parse(String(init?.body))]).toEqual([
      "/api/campaign/edit/templates/3/apply",
      "POST",
      { clip_ids: [1, 2] },
    ]);
  });

  it("rubrikförslagen har en varning, och den får saknas", async () => {
    const spy = stubFetch({ suggestions: ["What he did next"], warning: "Check it." });
    expect(await suggestHeadlines(1)).toEqual({ suggestions: ["What he did next"], warning: "Check it." });
    expect([call(spy)[0], call(spy)[1]?.method]).toEqual(["/api/campaign/clips/1/edit/headlines", "POST"]);
    stubFetch({ hook: "What he did next" });
    expect((await api.campaign.clips.suggestVersionHook(1)).warning).toBeUndefined();
  });

  it("listEditing tål ett klipp utan recept (length_s och version null)", async () => {
    const item = { clip_id: 7, title: "t", profile: "p", vod_id: "1", length_s: null, score: null, state: "not_opened", version: null };
    stubFetch([item]);
    expect(await listEditing()).toEqual([item]);
  });
});
