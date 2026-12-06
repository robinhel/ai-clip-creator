import { describe, expect, it, vi } from "vitest";

vi.mock("@/lib/api", () => ({ api: { campaign: { proxied: (p: string) => p } } }));

import type { MediaFile, Recipe } from "@/lib/recipe";
import { withMedia } from "./MediaPanel";

const recipe = (tracks: unknown[] = []) => ({ source: { in: 100, out: 110 }, tracks }) as unknown as Recipe;
const image = { src: "editor_media/412/bild.png", kind: "image", width: 100, height: 100, duration_s: null } as unknown as MediaFile;
const video = { src: "editor_media/412/film.mp4", kind: "video", width: 100, height: 100, duration_s: 4 } as unknown as MediaFile;
const TRANSFORM = { x: 0.5, y: 0.5, scale: 1, rotate: 0, opacity: 1 };

describe("withMedia", () => {
  it("lägger en bild i 3 s vid spelhuvudet", () => {
    expect(withMedia(recipe(), image, 2)!.tracks).toEqual([
      { id: "b1", type: "media", kind: "image", src: image.src, start: 2, end: 5, transform: TRANSFORM },
    ]);
  });

  it("en video får sin längd, högst till klippets slut", () => {
    expect(withMedia(recipe(), video, 1)!.tracks[0]).toMatchObject({ kind: "video", start: 1, end: 5 });
    expect(withMedia(recipe(), video, 8)!.tracks[0]).toMatchObject({ start: 8, end: 10 });
  });

  it("en bild nära slutet slutar vid klippets slut", () => {
    expect(withMedia(recipe(), image, 9)!.tracks[0]).toMatchObject({ start: 9, end: 10 });
  });

  it("ger null vid 20 mediaspår", () => {
    const full = Array.from({ length: 20 }, (_, i) => ({ id: `b${i + 1}`, type: "media" }));
    expect(withMedia(recipe(full), image, 0)).toBeNull();
  });
});
