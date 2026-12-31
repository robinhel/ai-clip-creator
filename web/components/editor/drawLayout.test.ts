import { describe, expect, it, vi } from "vitest";
import type { Layout } from "@/lib/recipe";
import { drawLayout, squareRect } from "./drawLayout";

describe("squareRect", () => {
  it("lägger kvadraten på y 420-1500 i 1080x1920", () => {
    expect(squareRect(1080, 1920)).toEqual([0, 420, 1080, 1080]);
  });
  it("räknar i andelar av canvasen", () => {
    expect(squareRect(540, 960)).toEqual([0, 210, 540, 540]);
  });
});

describe("drawLayout square", () => {
  it("ritar en kvadrat ur källans mitt i rutan, svart ovanför och under", () => {
    const ctx = { canvas: { width: 1080, height: 1920 }, fillStyle: "", fillRect: vi.fn(), drawImage: vi.fn() };
    const v = { videoWidth: 1920, videoHeight: 1080, readyState: 4 };
    const layout: Layout = { mode: "square", webcam: null, game: null, split: 0.4 };
    drawLayout(ctx as unknown as CanvasRenderingContext2D, v as unknown as HTMLVideoElement, layout);
    expect(ctx.fillRect).toHaveBeenCalledWith(0, 0, 1080, 1920);
    expect(ctx.drawImage).toHaveBeenCalledWith(v, 420, 0, 1080, 1080, 0, 420, 1080, 1080);
  });
});

describe("drawLayout split", () => {
  const draw = (game: Layout["game"], zoom?: { zoom: number; x: number; y: number }, mode: Layout["mode"] = "split", raw = false) => {
    const ctx = { canvas: { width: 1080, height: 1920 }, fillStyle: "", fillRect: vi.fn(), drawImage: vi.fn() };
    const v = raw ? { videoWidth: 1080, videoHeight: 1920, readyState: 4 } : { videoWidth: 1920, videoHeight: 1080, readyState: 4 };
    const layout: Layout = { mode, webcam: null, game, split: 0.4 };
    drawLayout(ctx as unknown as CanvasRenderingContext2D, v as unknown as HTMLVideoElement, layout, raw, null, zoom);
    expect(ctx.fillRect).toHaveBeenCalledWith(0, 0, 1080, 1920);
    return ctx.drawImage.mock.calls.map((call) => call.slice(1).map((v: number) => Math.round(v * 1e6) / 1e6 || 0));
  };
  it("ritar källans mitt i 9:8 över hela övre halvan, från kant till kant", () => {
    expect(draw(null)).toEqual([[352.5, 0, 1215, 1080, 0, 0, 1080, 960]]);
  });
  it("ritar receptets ruta i övre halvan", () => {
    expect(draw([0, 0, 0.5, 64 / 81])).toEqual([[0, 0, 960, 853.333333, 0, 0, 1080, 960]]);
  });
  it("zoomen rör bara klippets bild: källrutan krymper, platsen i övre halvan står still", () => {
    expect(draw(null, { zoom: 2, x: 0.5, y: 0.5 })).toEqual([[656.25, 270, 607.5, 540, 0, 0, 1080, 960]]);
    expect(draw(null, { zoom: 2, x: 0.25, y: 0.75 })).toEqual([[352.5, 540, 607.5, 540, 0, 0, 1080, 960]]);
  });
  it("ett färdigt 9:16-klipp i split zoomas också bara i övre halvan", () => {
    expect(draw(null, { zoom: 2, x: 0.5, y: 0.5 }, "split", true)).toEqual([
      [0, 0, 1080, 1920],
      [270, 240, 540, 480, 0, 0, 1080, 960],
    ]);
    expect(draw(null, undefined, "center", true)).toEqual([[0, 0, 1080, 1920]]);
  });
});

describe("drawLayout webcam", () => {
  const draw = (webcam: Layout["webcam"]) => {
    const ctx = { canvas: { width: 1080, height: 1920 }, fillStyle: "", fillRect: vi.fn(), drawImage: vi.fn() };
    const v = { videoWidth: 1920, videoHeight: 1080, readyState: 4 };
    drawLayout(ctx as unknown as CanvasRenderingContext2D, v as unknown as HTMLVideoElement, { mode: "webcam", webcam, game: [0, 0, 1, 1], split: 0.4 });
    return ctx.drawImage.mock.calls.map((call) => call.slice(1).map((n: number) => Math.round(n * 1e6) / 1e6));
  };
  it("ritar bara kameran över hela bilden, lika mycket beskuren på båda sidor", () => {
    expect(draw([0.5, 0.5, 0.3125, 0.4])).toEqual([[1138.5, 540, 243, 432, 0, 0, 1080, 1920]]);
  });
  it("utan ruta: källans mitt, som servern", () => {
    expect(draw(null)).toEqual([[656.25, 0, 607.5, 1080, 0, 0, 1080, 1920]]);
  });
});
