import { describe, expect, it } from "vitest";
import { parseLinkInput } from "./linkInput";

describe("parseLinkInput", () => {
  it("en Twitch-VOD ger VOD-id och start som förut, ingen url", () => {
    expect(parseLinkInput("https://www.twitch.tv/videos/2925991945?t=1h2m3s")).toEqual({
      vodId: "2925991945",
      startS: 3723,
      url: null,
    });
    expect(parseLinkInput(" 2925991945 ")).toEqual({ vodId: "2925991945", startS: null, url: null });
    // För få siffror är fortfarande ett VOD-id, så att Hem kan säga att det är för kort.
    expect(parseLinkInput("123")).toEqual({ vodId: "123", startS: null, url: null });
  });

  it("Twitchs spelarlänk ger VOD-id, med och utan v, en kanal i spelaren ger url", () => {
    const vod = { vodId: "2925991945", startS: null, url: null };
    expect(parseLinkInput("https://player.twitch.tv/?video=v2925991945")).toEqual(vod);
    expect(parseLinkInput("https://player.twitch.tv/?video=2925991945")).toEqual(vod);
    expect(parseLinkInput("https://player.twitch.tv/?parent=example.com&video=v2925991945")).toEqual(vod);
    const channel = "https://player.twitch.tv/?channel=skiimasktimmy";
    expect(parseLinkInput(channel)).toEqual({ vodId: null, startS: null, url: channel });
  });

  it("en annan http(s)-länk ger url", () => {
    const youtube = "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=42s";
    expect(parseLinkInput(youtube)).toEqual({ vodId: null, startS: null, url: youtube });
    expect(parseLinkInput(" https://youtu.be/dQw4w9WgXcQ ").url).toBe("https://youtu.be/dQw4w9WgXcQ");
    expect(parseLinkInput("http://example.com/files/stream.mp4").url).toBe("http://example.com/files/stream.mp4");
    // Ett Twitch-klipp är ingen VOD men en video.
    expect(parseLinkInput("https://clips.twitch.tv/FunnyClip").url).toBe("https://clips.twitch.tv/FunnyClip");
  });

  it("annat ger inget", () => {
    const none = { vodId: null, startS: null, url: null };
    expect(parseLinkInput("")).toEqual(none);
    expect(parseLinkInput("www.youtube.com/watch?v=dQw4w9WgXcQ")).toEqual(none);
    expect(parseLinkInput("funny clips")).toEqual(none);
    expect(parseLinkInput("ftp://example.com/stream.mp4")).toEqual(none);
    expect(parseLinkInput("javascript:alert(1)")).toEqual(none);
    expect(parseLinkInput("https://localhost")).toEqual(none);
  });
});
