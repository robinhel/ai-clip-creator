import { describe, expect, it } from "vitest";
import { serverText, youtubeBody } from "./youtubeForm";

describe("youtubeBody", () => {
  it("har inget made_for_kids och inga taggar, servern fyller i dem", () => {
    const body = youtubeBody({ channelId: "kanal", title: "  Titel #tjr  ", description: "Text", privacy: "public", notify: true });
    expect(body).toEqual({ channel_id: "kanal", title: "Titel #tjr", description: "Text", privacy: "public", notify_subscribers: true });
    expect(body).not.toHaveProperty("made_for_kids");
    expect(body).not.toHaveProperty("tags");
  });
});

describe("serverText", () => {
  it("byter förvalet mot serverns text när fältet är orört", () => {
    expect(serverText("Klippets titel", "Klippets titel", "Ny titel #tjr")).toBe("Ny titel #tjr");
  });

  it("behåller det Robin har skrivit", () => {
    expect(serverText("Egen titel", "Klippets titel", "Ny titel #tjr")).toBe("Egen titel");
  });

  it("behåller förvalet när servern inte har någon text", () => {
    expect(serverText("Klippets titel", "Klippets titel", "")).toBe("Klippets titel");
  });
});
