import { afterEach, describe, expect, it, vi } from "vitest";
import { generalApi, splitList, type GeneralSettings } from "./generalApi";

const settings: GeneralSettings = {
  forbidden_words: ["casino"],
  overlay: { required: true, file: "general.png", has_image: true },
  caption: { template: "{hook}", hashtags: ["#fyp"] },
};

describe("generalApi", () => {
  afterEach(() => vi.unstubAllGlobals());

  function stubFetch(answer: unknown, status = 200) {
    const spy = vi.fn(async () => new Response(JSON.stringify(answer), { status }));
    vi.stubGlobal("fetch", spy);
    return spy;
  }
  const call = (spy: ReturnType<typeof stubFetch>) => spy.mock.calls[0] as unknown as [string, RequestInit | undefined];

  it("reads the settings", async () => {
    const spy = stubFetch(settings);
    expect(await generalApi.settings()).toEqual(settings);
    expect(call(spy)[0]).toBe("/api/campaign/general/settings");
  });

  it("saves the settings with PUT", async () => {
    const spy = stubFetch(settings);
    await generalApi.save(settings);
    const [url, init] = call(spy);
    expect([url, init?.method, JSON.parse(String(init?.body))]).toEqual(["/api/campaign/general/settings", "PUT", settings]);
  });

  it("uploads the overlay as the field file", async () => {
    const spy = stubFetch(settings);
    await generalApi.overlay(new File(["x"], "o.png"));
    const [url, init] = call(spy);
    expect([url, init?.method]).toEqual(["/api/campaign/general/overlay", "POST"]);
    expect((init?.body as FormData).get("file")).toBeInstanceOf(File);
  });

  it("reads the top clips", async () => {
    const spy = stubFetch([]);
    expect(await generalApi.winners()).toEqual([]);
    expect(call(spy)[0]).toBe("/api/campaign/general/winners");
  });

  it("gives the server's text on an error", async () => {
    stubFetch({ detail: "Bad word list" }, 400);
    await expect(generalApi.save(settings)).rejects.toThrow("Bad word list");
  });

  it("gives the first validation message on 422", async () => {
    stubFetch({ detail: [{ loc: ["body", "caption"], msg: "Only {title} is allowed", type: "value_error" }] }, 422);
    await expect(generalApi.save(settings)).rejects.toThrow("Only {title} is allowed");
  });

  it("gives the text on 400", async () => {
    stubFetch({ detail: "Upload an image first." }, 400);
    await expect(generalApi.save(settings)).rejects.toThrow("Upload an image first.");
  });
});

describe("splitList", () => {
  it("splits words on commas and keeps phrases", () => {
    expect(splitList("casino, promo code,, gambling ")).toEqual(["casino", "promo code", "gambling"]);
  });
  it("splits hashtags on spaces too", () => {
    expect(splitList("#gaming  #fyp,#clips", true)).toEqual(["#gaming", "#fyp", "#clips"]);
  });
});
