import { afterEach, describe, expect, it, vi } from "vitest";
import { CleanupError, cleanupApi, cleanupError, errorText } from "./cleanupApi";

describe("cleanupError", () => {
  it("reads a 409 with message, reasons and posts", () => {
    const post = { id: 3, platform: "tiktok", account: "a", url: "https://x", status: "posted", views: 10 };
    const err = cleanupError(409, { message: "The clip has posts.", reasons: ["1 post on TikTok"], posts: [post] });
    expect(err.status).toBe(409);
    expect(err.message).toBe("The clip has posts.");
    expect(err.reasons).toEqual(["1 post on TikTok"]);
    expect(err.posts).toEqual([post]);
  });

  it("reads a plain text detail", () => {
    const err = cleanupError(404, "Campaign not found");
    expect(err.message).toBe("Campaign not found");
    expect(err.reasons).toEqual([]);
  });

  it("says when the app server is not running", () => {
    expect(cleanupError(503, "Backend unavailable").message).toContain("not running");
  });

  it("falls back to the status for an unknown detail", () => {
    expect(cleanupError(500, undefined).message).toContain("500");
  });
});

describe("errorText", () => {
  it("adds the reasons after the message", () => {
    expect(errorText(new CleanupError("Cannot delete.", 409, ["A run is running.", "A post waits."]), "x")).toBe(
      "Cannot delete. A run is running. A post waits."
    );
  });

  it("uses the fallback for something that is not an error", () => {
    expect(errorText("nope", "Could not delete")).toBe("Could not delete");
  });
});

describe("cleanupApi calls", () => {
  afterEach(() => vi.unstubAllGlobals());

  function stubFetch(answer: unknown) {
    const spy = vi.fn(async () => new Response(JSON.stringify(answer), { status: 200 }));
    vi.stubGlobal("fetch", spy);
    return spy;
  }
  const sent = (spy: ReturnType<typeof stubFetch>) => {
    const [url, init] = spy.mock.calls[0] as unknown as [string, RequestInit];
    return { url, method: init.method, body: JSON.parse(String(init.body)) };
  };

  it("reads the deleted campaigns", async () => {
    const list = [{ id: "old", name: "Old campaign", earned: 12.5, paid: 10 }];
    const spy = stubFetch({ campaigns: list });
    expect(await cleanupApi.deleted()).toEqual(list);
    expect((spy.mock.calls[0] as unknown[])[0]).toBe("/api/campaign/deleted");
  });

  it.each([
    ["backups", "/api/campaign/cleanup/backups"],
    ["scheduled", "/api/campaign/cleanup/scheduled"],
    ["scout", "/api/campaign/cleanup/scout"],
  ] as const)("sends dry_run to %s both ways", async (name, url) => {
    for (const dryRun of [true, false]) {
      const spy = stubFetch({});
      await cleanupApi[name](dryRun);
      expect(sent(spy)).toEqual({ url, method: "POST", body: { dry_run: dryRun } });
    }
  });
});
