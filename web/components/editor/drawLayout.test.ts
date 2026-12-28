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
  const draw = (game: Layout["game"]) => {
    const ctx = { canvas: { width: 1080, height: 1920 }, fillStyle: "", fillRect: vi.fn(), drawImage: vi.fn() };
    const v = { videoWidth: 1920, videoHeight: 1080, readyState: 4 };
    const layout: Layout = { mode: "split", webcam: null, game, split: 0.4 };
    drawLayout(ctx as unknown as CanvasRenderingContext2D, v as unknown as HTMLVideoElement, layout);
    expect(ctx.fillRect).toHaveBeenCalledWith(0, 0, 1080, 1920);
    return ctx.drawImage.mock.calls[0].slice(1).map((v: number) => Math.round(v * 1e6) / 1e6);
  };
  it("ritar den förvalda rutan i y 420-960", () => {
    expect(draw(null)).toEqual([240, 90, 1440, 720, 0, 420, 1080, 540]);
  });
  it("ritar receptets ruta i y 420-960", () => {
    expect(draw([0, 0, 0.5, 4 / 9])).toEqual([0, 0, 960, 480, 0, 420, 1080, 540]);
  });
});
