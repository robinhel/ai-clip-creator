import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "./api";
import { receptbokApi } from "./receptbokApi";

// Svaren har formen i kontraktet för Receptboken.
describe("receptbokens API", () => {
  afterEach(() => vi.unstubAllGlobals());

  function stubFetch(answer: unknown, status = 200) {
    const spy = vi.fn(async () => new Response(JSON.stringify(answer), { status }));
    vi.stubGlobal("fetch", spy);
    return spy;
  }
  const call = (spy: ReturnType<typeof stubFetch>) => spy.mock.calls[0] as unknown as [string, RequestInit | undefined];

  it("analyze postar länkarna som JSON med kampanj och genre", async () => {
    const spy = stubFetch({ id: 1, status: "running" }, 202);
    await receptbokApi.analyze({ urls: ["https://youtu.be/x"], profile: null, genre: "prat" });
    const [url, init] = call(spy);
    expect([url, init?.method, JSON.parse(String(init?.body))]).toEqual([
      "/api/campaign/receptbok",
      "POST",
      { urls: ["https://youtu.be/x"], profile: null, genre: "prat" },
    ]);
  });

  it("upload postar filerna som FormData med files, profile och genre", async () => {
    const spy = stubFetch({ id: 2, status: "running" }, 202);
    const a = new File(["a"], "a.mp4");
    const b = new File(["b"], "b.mp4");
    await receptbokApi.upload([a, b], "tjr", null);
    const [url, init] = call(spy);
    expect([url, init?.method]).toEqual(["/api/campaign/receptbok/upload", "POST"]);
    const form = init?.body as FormData;
    expect(form).toBeInstanceOf(FormData);
    expect((form.getAll("files") as File[]).map((f) => f.name)).toEqual(["a.mp4", "b.mp4"]);
    expect(form.get("profile")).toBe("tjr");
    expect(form.get("genre")).toBeNull();
  });

  it("409 ger texten att en analys redan körs", async () => {
    stubFetch({ detail: "busy" }, 409);
    await expect(receptbokApi.analyze({ urls: ["https://youtu.be/x"], profile: null, genre: null })).rejects.toThrow(
      "An analysis is already running"
    );
  });

  it("400 ger serverns text", async () => {
    stubFetch({ detail: "The link is not a video." }, 400);
    await expect(receptbokApi.analyze({ urls: ["https://x.se"], profile: null, genre: null })).rejects.toThrow("The link is not a video.");
  });

  it("list läser med filter och tål 404 som en tom lista", async () => {
    const spy = stubFetch({ running: true, recipes: [] });
    expect(await receptbokApi.list({ profile: "tjr" })).toEqual({ running: true, recipes: [] });
    expect(call(spy)[0]).toBe("/api/campaign/receptbok?profile=tjr");
    stubFetch({ detail: "Not Found" }, 404);
    expect(await receptbokApi.list({ profile: null })).toEqual({ running: false, recipes: [] });
  });

  it("list utan kampanj skickar inget filter, så att alla recept visas", async () => {
    const spy = stubFetch({ running: false, recipes: [] });
    await receptbokApi.list({ profile: null });
    expect(call(spy)[0]).toBe("/api/campaign/receptbok");
  });

  it("thumbUrl pekar på miniatyren", () => {
    expect(receptbokApi.thumbUrl(12, 0, 2)).toBe("/api/campaign/receptbok/12/thumbs/0/2");
  });

  it("chats.create skickar recipe_id när det finns", async () => {
    const spy = stubFetch({ id: 5 }, 201);
    await api.campaign.chats.create("tjr", "Find moments", undefined, 12);
    expect(JSON.parse(String(call(spy)[1]?.body))).toEqual({ message: "Find moments", recipe_id: 12 });
    const old = stubFetch({ id: 6 }, 201);
    await api.campaign.chats.create("tjr", "", "https://youtu.be/x");
    expect(JSON.parse(String(call(old)[1]?.body))).toEqual({ message: "", model_url: "https://youtu.be/x" });
  });
});
