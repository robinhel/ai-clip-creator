import { describe, expect, it } from "vitest";
import { CAPTION_MAX, captionLength, captionReason, instagramBusy, instagramName, instagramUploadText, limitText, loggedIn, loginExpiry, uploadBlock, usableAccounts } from "./instagram";
import type { InstagramAccount } from "./types";

const account = (over: Partial<InstagramAccount> = {}): InstagramAccount => ({
  ig_user_id: "1",
  username: "nova_plays",
  name: "Nova",
  avatar_url: null,
  page_name: "Nova Plays",
  connected: true,
  needs_login: false,
  expires_at: null,
  ...over,
});

describe("instagramUploadText", () => {
  it("säger vad som händer i varje läge", () => {
    expect(instagramUploadText({ status: "uploading", error: null })).toBe("Uploading…");
    expect(instagramUploadText({ status: "processing", error: null })).toBe("Instagram is processing the video.");
    expect(instagramUploadText({ status: "published", error: null })).toBe("Published on Instagram.");
  });

  it("visar serverns feltext som den är", () => {
    expect(instagramUploadText({ status: "failed", error: "Instagram did not finish the video in time. Nothing was posted. Try again." })).toBe(
      "Failed: Instagram did not finish the video in time. Nothing was posted. Try again."
    );
    expect(instagramUploadText({ status: "failed", error: null })).toBe("Failed: unknown error");
  });
});

describe("instagramBusy", () => {
  it("är sant bara medan uppladdningen är på väg", () => {
    expect(instagramBusy({ status: "uploading" })).toBe(true);
    expect(instagramBusy({ status: "processing" })).toBe(true);
    expect(instagramBusy({ status: "published" })).toBe(false);
    expect(instagramBusy({ status: "failed" })).toBe(false);
    expect(instagramBusy(null)).toBe(false);
  });
});

describe("instagramName", () => {
  it("visar @username, annars namnet", () => {
    expect(instagramName(account())).toBe("@nova_plays");
    expect(instagramName(account({ username: null }))).toBe("Nova");
    expect(instagramName(account({ username: null, name: null }))).toBe("Instagram account");
  });
});

describe("usableAccounts", () => {
  it("tar bara med kopplade konton med giltig inloggning", () => {
    const accounts = [account(), account({ ig_user_id: "2", needs_login: true }), account({ ig_user_id: "3", connected: false })];
    expect(usableAccounts({ configured: true, redirect_uri: "", accounts }).map((a) => a.ig_user_id)).toEqual(["1"]);
    expect(usableAccounts(null)).toEqual([]);
    expect(loggedIn(account())).toBe(true);
    expect(loggedIn(account({ needs_login: true }))).toBe(false);
  });
});

describe("uploadBlock", () => {
  const status = (accounts: InstagramAccount[]) => ({ configured: true, redirect_uri: "", accounts });

  it("säger att inget konto är kopplat när listan är tom", () => {
    expect(uploadBlock(status([]))).toBe("none");
  });

  it("säger att inloggningen har gått ut när kontot är kopplat men måste logga in igen", () => {
    expect(uploadBlock(status([account({ needs_login: true })]))).toBe("expired");
    expect(uploadBlock(status([account({ connected: false, needs_login: true })]))).toBe("expired");
  });

  it("stoppar inget när minst ett konto går att posta på", () => {
    expect(uploadBlock(status([account()]))).toBeNull();
    expect(uploadBlock(status([account({ needs_login: true }), account({ ig_user_id: "2" })]))).toBeNull();
  });
});

describe("captionReason", () => {
  it("godkänner en caption upp till 2200 tecken", () => {
    expect(captionReason("Clutch! #ad")).toBeNull();
    expect(captionReason("a".repeat(CAPTION_MAX))).toBeNull();
  });

  it("stoppar en tom och en för lång caption", () => {
    expect(captionReason("  \n")).toBe("Enter a caption.");
    expect(captionReason("a".repeat(CAPTION_MAX + 1))).toBe("The caption can be at most 2200 characters.");
  });

  it("räknar en emoji som ett tecken", () => {
    expect(captionLength("🔥🔥")).toBe(2);
    expect(captionReason("🔥".repeat(CAPTION_MAX))).toBeNull();
  });
});

describe("limitText", () => {
  it("skriver kvoten och säger när den är full", () => {
    expect(limitText({ quota_usage: 3, quota_total: 50 })).toEqual({ text: "3 of 50 posts used in the last 24 hours", full: false });
    expect(limitText({ quota_usage: 50, quota_total: 50 }).full).toBe(true);
  });
});

describe("loginExpiry", () => {
  const now = Date.parse("2026-11-30T12:00:00Z");

  it("skriver datumet i Stockholmstid", () => {
    expect(loginExpiry("2027-01-29T10:00:00Z", now)).toEqual({ text: "Login expires Jan 29, 2027", soon: false });
    // Serverns tider utan tidszon är UTC: 23:30 UTC är nästa dag i Stockholm.
    expect(loginExpiry("2027-01-29T23:30:00", now)?.text).toBe("Login expires Jan 30, 2027");
  });

  it("varnar när det är mindre än en vecka kvar eller redan passerat", () => {
    expect(loginExpiry("2026-12-03T12:00:00Z", now)).toEqual({ text: "Login expires Dec 3, 2026", soon: true });
    expect(loginExpiry("2026-11-29T12:00:00Z", now)).toEqual({ text: "The login has expired", soon: true });
  });

  it("ger null utan tid eller med en trasig tid", () => {
    expect(loginExpiry(null, now)).toBeNull();
    expect(loginExpiry("inte en tid", now)).toBeNull();
  });
});
