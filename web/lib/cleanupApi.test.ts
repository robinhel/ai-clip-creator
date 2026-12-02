import { describe, expect, it } from "vitest";
import { CleanupError, cleanupError, errorText } from "./cleanupApi";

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
