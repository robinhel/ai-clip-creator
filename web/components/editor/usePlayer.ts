"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { keptPieces, recipeLength, type Recipe } from "@/lib/recipe";
import { locate, outputAt } from "./editorMath";

/** Spelaren: en video ur källan som hoppar över cuts och spelar cold_open först.
 * t är tiden på det färdiga klippet, rel tiden i receptet (från source.in). */
export function usePlayer(recipe: Recipe) {
  const video = useRef<HTMLVideoElement>(null);
  const pieces = useMemo(() => keptPieces(recipe), [recipe]);
  const length = useMemo(() => recipeLength(recipe), [recipe]);
  const [playing, setPlaying] = useState(false);
  const [t, setT] = useState(0);
  const [rel, setRel] = useState(pieces[0]?.[0] ?? 0);
  const index = useRef(0);
  // Senaste bitarna och in-punkten för uppspelningens loop, utan att starta om den vid varje ändring.
  const cold = recipe.cold_open !== null;
  const live = useRef({ pieces, start: recipe.source.in, cold });
  useEffect(() => {
    live.current = { pieces, start: recipe.source.in, cold };
    if (index.current >= pieces.length) index.current = Math.max(0, pieces.length - 1);
  }, [pieces, recipe.source.in, cold]);

  const seekOutput = useCallback((next: number) => {
    const { pieces: list, start } = live.current;
    if (!list.length) return;
    const at = locate(list, next);
    index.current = at.index;
    if (video.current) video.current.currentTime = start + at.rel;
    setT(outputAt(list, at.index, at.rel));
    setRel(at.rel);
  }, []);

  /** Hoppa till en tid i receptet (tidslinjen). I ett cut visas bilden där, och uppspelningen fortsätter vid nästa bit. */
  const seekRel = useCallback((r: number) => {
    const { pieces: list, start, cold: hasCold } = live.current;
    if (video.current) video.current.currentTime = start + r;
    setRel(r);
    if (!list.length) return;
    // Cold open (första biten när den finns) hoppas över: tidslinjen visar huvuddelen.
    const first = hasCold && list.length > 1 ? 1 : 0;
    let i = list.findIndex(([a, b], k) => k >= first && a <= r && r < b);
    if (i < 0) i = list.findIndex(([a], k) => k >= first && a > r);
    if (i < 0) i = list.length - 1;
    index.current = i;
    setT(outputAt(list, i, r));
  }, []);

  useEffect(() => {
    if (!playing) return;
    let frame = 0;
    const tick = () => {
      const v = video.current;
      if (!v) return;
      const { pieces: list, start } = live.current;
      const piece = list[index.current];
      if (piece) {
        const r = v.currentTime - start;
        if (r >= piece[1] || r < piece[0] - 0.05) {
          const next = r < piece[0] - 0.05 ? index.current : index.current + 1;
          if (next >= list.length) {
            v.pause();
            index.current = 0;
            v.currentTime = start + list[0][0];
            setT(0);
            setRel(list[0][0]);
            return;
          }
          index.current = next;
          v.currentTime = start + list[next][0];
        } else {
          setT(outputAt(list, index.current, r));
          setRel(r);
        }
      }
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [playing]);

  const toggle = useCallback(() => {
    const v = video.current;
    if (!v) return;
    if (!v.paused) return v.pause();
    if (t >= length - 0.05) seekOutput(0);
    v.play().catch(() => {});
  }, [t, length, seekOutput]);

  const events = {
    onPlay: () => setPlaying(true),
    onPause: () => setPlaying(false),
  };

  return { video, pieces, length, playing, t, rel, toggle, seekOutput, seekRel, events };
}

export type Player = ReturnType<typeof usePlayer>;
