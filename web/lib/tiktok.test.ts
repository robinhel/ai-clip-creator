import { describe, expect, it } from "vitest";
import { TIKTOK_WAIT, tiktokUploadText } from "./tiktok";

const base = { error: null, display_name: null, post_url: null };

describe("tiktokUploadText", () => {
  it("säger att det kan ta några minuter medan TikTok publicerar, med samma ord som servern", () => {
    expect(tiktokUploadText({ ...base, mode: "direct", status: "processing" })).toBe(
      "TikTok is publishing the clip. It can take a few minutes before it shows on the profile."
    );
  });

  it("har ingen väntetext när klippet är publicerat, för raden står kvar på gamla klipp", () => {
    const link = tiktokUploadText({ ...base, mode: "direct", status: "published", post_url: "https://www.tiktok.com/@nova/video/1" });
    const noLink = tiktokUploadText({ ...base, mode: "direct", status: "published" });
    expect(link).toBe("Published on TikTok");
    expect(noLink).toBe("Published as private (Only me). The post has no link.");
    expect(link + noLink).not.toContain(TIKTOK_WAIT);
  });

  it("visar serverns feltext som den är", () => {
    expect(tiktokUploadText({ ...base, mode: "direct", status: "failed", error: "Too many posts." })).toBe("Failed: Too many posts.");
    expect(tiktokUploadText({ ...base, mode: "direct", status: "failed" })).toBe("Failed: unknown error");
  });

  it("säger var utkastet ligger", () => {
    expect(tiktokUploadText({ ...base, mode: "draft", status: "uploaded", display_name: "Nova" })).toBe("Draft in the inbox of Nova");
    expect(tiktokUploadText({ ...base, mode: "draft", status: "uploaded" })).toBe("Draft in the TikTok inbox");
  });
});
