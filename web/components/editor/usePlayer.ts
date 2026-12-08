"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { musicFileUrl } from "@/lib/api";
import { keptPieces, mutedAt, outputWords, recipeLength, type MusicTrack, type Recipe, type SfxTrack } from "@/lib/recipe";
import { clamp, duckGain, locate, outputAt, relToOutput } from "./editorMath";

type Sound = MusicTrack | SfxTrack;
const soundKey = (tr: Sound) => `${tr.id}:${tr.src}`;
// Mer fel än så mellan ljudet och videon: hoppa i ljudet.
const DRIFT_S = 0.3;

/** Ljudets volym vid den färdiga tiden t, eller null när det inte ska höras. start och end på det färdiga klippet. */
function soundGain(tr: Sound, t: number, start: number, end: number, speech: { start: number; end: number }[]): number | null {
  if (t < start || t >= end) return null;
  if (tr.type === "sfx") return tr.volume;
  let gain = tr.volume;
  if (tr.fade_in > 0) gain *= Math.min(1, (t - start) / tr.fade_in);
  if (tr.fade_out > 0) gain *= Math.min(1, (end - t) / tr.fade_out);
  if (tr.duck) gain *= duckGain(speech, t);
  return gain;
}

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
  const sounds = useMemo(() => recipe.tracks.filter((tr): tr is Sound => tr.type === "music" || tr.type === "sfx"), [recipe.tracks]);
  const speech = useMemo(() => outputWords(recipe), [recipe]);
  const mute = recipe.mute;
  const live = useRef({ pieces, start: recipe.source.in, cold, sounds, speech, length, mute });
  useEffect(() => {
    live.current = { pieces, start: recipe.source.in, cold, sounds, speech, length, mute };
    if (index.current >= pieces.length) index.current = Math.max(0, pieces.length - 1);
  }, [pieces, recipe.source.in, cold, sounds, speech, length, mute]);

  // Musik och ljudeffekter: ett <audio> per spår, som följer den färdiga tiden.
  const audios = useRef(new Map<string, HTMLAudioElement>());
  useEffect(() => {
    const map = audios.current;
    for (const tr of sounds) if (!map.has(soundKey(tr))) map.set(soundKey(tr), new Audio(musicFileUrl(tr.src)));
    for (const [key, a] of map) {
      if (sounds.some((tr) => soundKey(tr) === key)) continue;
      a.pause();
      map.delete(key);
    }
  }, [sounds]);
  useEffect(() => {
    const map = audios.current;
    return () => {
      for (const a of map.values()) a.pause();
      map.clear();
    };
  }, []);

  /** Ljuden i takt med den färdiga tiden t. on false: allt tyst. */
  const syncSounds = useCallback((t: number, on: boolean) => {
    const { pieces: list, cold: hasCold, sounds: tracks, speech: words, length: total } = live.current;
    for (const tr of tracks) {
      const a = audios.current.get(soundKey(tr));
      if (!a) continue;
      const start = relToOutput(list, tr.start, hasCold);
      const end = tr.type === "music" && tr.end != null ? relToOutput(list, tr.end, hasCold) : total;
      const pos = (tr.type === "music" ? tr.offset : 0) + t - start;
      const gain = on ? soundGain(tr, t, start, end, words) : null;
      if (gain === null || (a.duration && pos >= a.duration)) {
        if (!a.paused) a.pause();
        continue;
      }
      a.volume = clamp(gain, 0, 1);
      if (Math.abs(a.currentTime - pos) > DRIFT_S) a.currentTime = pos;
      if (a.paused) a.play().catch(() => {});
    }
  }, []);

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
    if (!playing) {
      syncSounds(0, false);
      return;
    }
    let frame = 0;
    const tick = () => {
      const v = video.current;
      if (!v) return;
      const { pieces: list, start, mute: muted } = live.current;
      const piece = list[index.current];
      if (piece) {
        const r = v.currentTime - start;
        // Källans ljud är tyst inom mute, som vid renderingen.
        v.muted = mutedAt(muted, r);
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
          const now = outputAt(list, index.current, r);
          setT(now);
          setRel(r);
          syncSounds(now, true);
        }
      }
      frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [playing, syncSounds]);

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
