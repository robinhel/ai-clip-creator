"use client";

import { useEffect, type RefObject } from "react";
import type { Box, Layout } from "@/lib/recipe";
import { clamp, coverRect, splitBox } from "./editorMath";

const FULL: Box = [0, 0, 1, 1];

/** Rita rutan rect ur videon in i målet (x, y, w, h), beskuren som cover. */
function drawCover(ctx: CanvasRenderingContext2D, v: HTMLVideoElement, rect: Box, x: number, y: number, w: number, h: number) {
  if (w <= 0 || h <= 0) return;
  const [sx, sy, sw, sh] = coverRect(rect, v.videoWidth, v.videoHeight, w / h);
  ctx.drawImage(v, sx, sy, sw, sh, x, y, w, h);
}

/** square: kvadratens ruta (x, y, w, h) i canvasen. I 1080x1920 från y 420 till 1500, hela bredden. */
export function squareRect(W: number, H: number): [number, number, number, number] {
  return [0, (H * 420) / 1920, W, W];
}

/** Bildrutan i 9:16 som layouten säger. stacked och webcam: kamerarutan överst och spelrutan under (split).
 * center: mitten. zoom: spelrutan över hela bilden. fit: hela bilden med svart ovanför och under.
 * face: full höjd, beskuren runt ansiktets mitt faceX (andel av källans bredd); utan faceX som center.
 * square: en kvadrat ur källans mitt (squareRect), svart ovanför och under.
 * split: spelrutan (2:1) på y 420 till 960, svart ovanför. Bakgrundsvideon ligger som ett eget lager i Stage.
 * raw: råklippet är redan 9:16 och visas helt.
 * shortcut: webcam och zoom ritas enklast möjligt; Exact frame visar serverns bild. */
export function drawLayout(ctx: CanvasRenderingContext2D, v: HTMLVideoElement, layout: Layout, raw = false, faceX: number | null = null) {
  const { width: W, height: H } = ctx.canvas;
  ctx.fillStyle = "#000";
  ctx.fillRect(0, 0, W, H);
  if (!v.videoWidth || v.readyState < 2) return;
  if (raw) {
    ctx.drawImage(v, 0, 0, W, H);
  } else if (layout.mode === "stacked" || layout.mode === "webcam") {
    const top = Math.round(H * layout.split);
    drawCover(ctx, v, layout.webcam ?? FULL, 0, 0, W, top);
    drawCover(ctx, v, layout.game ?? FULL, 0, top, W, H - top);
  } else if (layout.mode === "zoom") {
    drawCover(ctx, v, layout.game ?? FULL, 0, 0, W, H);
  } else if (layout.mode === "face" && faceX !== null) {
    const cw = Math.min(v.videoWidth, (v.videoHeight * W) / H);
    const sx = clamp(faceX * v.videoWidth - cw / 2, 0, v.videoWidth - cw);
    ctx.drawImage(v, sx, 0, cw, v.videoHeight, 0, 0, W, H);
  } else if (layout.mode === "square") {
    drawCover(ctx, v, FULL, ...squareRect(W, H));
  } else if (layout.mode === "split") {
    drawCover(ctx, v, layout.game ?? splitBox(v.videoWidth, v.videoHeight), 0, (H * 420) / 1920, W, (H * 540) / 1920);
  } else if (layout.mode === "fit") {
    const h = (W / v.videoWidth) * v.videoHeight;
    ctx.drawImage(v, 0, (H - h) / 2, W, h);
  } else {
    drawCover(ctx, v, FULL, 0, 0, W, H);
  }
}

/** Ritar om canvasen varje bildruta medan komponenten finns. draw får läsa senaste värden via sin closure. */
export function useCanvasLoop(canvas: RefObject<HTMLCanvasElement | null>, draw: (ctx: CanvasRenderingContext2D) => void) {
  useEffect(() => {
    let frame = 0;
    const tick = () => {
      const ctx = canvas.current?.getContext("2d");
      if (ctx) draw(ctx);
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [canvas, draw]);
}
