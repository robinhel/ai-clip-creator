"use client";

import { memo, useEffect, useState } from "react";
import { Loader2, Music, Plus, Sparkles, Trash2, Upload, Zap } from "lucide-react";
import { Button } from "@/components/ui/button";
import { addMusic, listMusic, musicFileUrl, suggestMusic, updateMusic } from "@/lib/api";
import { clipDuration, type MusicTrack, type MusicTrackInfo, type Recipe, type SfxTrack } from "@/lib/recipe";
import { updateTrack } from "./editorMath";
import { isEffectSound } from "./effects";
import { limitText, songProblem, withSound, type SongForm } from "./panelMath";
import { CheckField, Field, NumberField, SelectField, TextField } from "./fields";
import type { Apply } from "./types";

const time = (s: number | null | undefined) => (s == null ? "?" : `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, "0")}`);

interface Props {
  recipe: Recipe;
  apply: Apply;
  clipId: number;
  /** Spelhuvudet i receptets tid. En funktion, så att panelen inte ritas om för varje bildruta. */
  time: () => number;
  /** En licens är sparad: regelpanelen ska visa det nya läget. */
  onLicense?: () => void;
}

export const MusicPanel = memo(function MusicPanel({ recipe, apply, clipId, time: t, onLicense }: Props) {
  const [songs, setSongs] = useState<MusicTrackInfo[] | null>(null);
  const [moods, setMoods] = useState<string[]>(["hype", "chaos", "calm", "sfx"]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [idea, setIdea] = useState<{ track_id: string; why: string } | null>(null);
  const sounds = recipe.tracks.filter((tr): tr is MusicTrack | SfxTrack => tr.type === "music" || tr.type === "sfx");
  // Effektljuden ligger i alla kampanjers bibliotek, men är inga låtar.
  const music = songs?.filter((s) => !isEffectSound(s.id));
  const title = (id: string) => songs?.find((s) => s.id === id)?.title ?? id;

  async function load() {
    try {
      const answer = await listMusic(clipId);
      setSongs(answer.tracks);
      if (answer.moods.length) setMoods(answer.moods);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load the music library");
    }
  }
  useEffect(() => void load(), [clipId]);

  function add(song: MusicTrackInfo, type: "music" | "sfx") {
    const next = withSound(recipe, song, t(), type);
    if (next) apply(next);
    else setError(limitText(recipe, type));
  }

  async function suggest() {
    setBusy(true);
    setError(null);
    try {
      setIdea(await suggestMusic(clipId));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not suggest a song");
    } finally {
      setBusy(false);
    }
  }

  // sfx har samma volume och start; offset och duck ändras bara på musik.
  const change = (id: string, patch: Partial<MusicTrack>, merge: string) =>
    apply(updateTrack<MusicTrack>(recipe, id, (tr) => ({ ...tr, ...patch })), `${merge}-${id}`);
  const ideaSong = idea && songs?.find((s) => s.id === idea.track_id);

  return (
    <div className="space-y-5">
      {error && (
        <p role="alert" className="text-sm text-[#fca5a5]">
          {error}
        </p>
      )}

      <section className="space-y-2">
        <h3 className="text-sm font-medium">In the clip</h3>
        {!sounds.length && <p className="text-xs text-muted-foreground">No music or sound effects yet.</p>}
        {sounds.map((tr) => (
          <div key={tr.id} className="space-y-2 rounded-lg border border-line p-2">
            <div className="flex items-center justify-between gap-2 text-sm">
              <span className="truncate">
                {tr.type === "music" ? "Music" : "Sound effect"}: {title(tr.src)}
              </span>
              <Button variant="ghost" size="icon" aria-label={`Remove ${title(tr.src)}`} onClick={() => apply({ ...recipe, tracks: recipe.tracks.filter((x) => x.id !== tr.id) })}>
                <Trash2 aria-hidden />
              </Button>
            </div>
            <div className="grid grid-cols-2 gap-2">
              <NumberField label="Volume (0-1)" value={tr.volume ?? 0.25} min={0} max={1} onChange={(v) => change(tr.id, { volume: v }, "volume")} />
              <NumberField label="Start (s)" value={tr.start} min={0} max={clipDuration(recipe)} onChange={(v) => change(tr.id, { start: v }, "start")} />
              {tr.type === "music" && (
                <NumberField label="Start in the song (s)" value={tr.offset ?? 0} min={0} onChange={(v) => change(tr.id, { offset: v }, "offset")} />
              )}
            </div>
            {tr.type === "music" && <CheckField label="Lower the music when someone talks" checked={tr.duck ?? true} onChange={(v) => change(tr.id, { duck: v }, "duck")} />}
          </div>
        ))}
      </section>

      <section className="space-y-2">
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-sm font-medium">Library</h3>
          <Button variant="outline" size="sm" onClick={() => void suggest()} disabled={busy || !music?.some((s) => s.license)}>
            {busy ? <Loader2 className="animate-spin" aria-hidden /> : <Sparkles aria-hidden />}
            Suggest a song (costs a little)
          </Button>
        </div>
        {idea && (
          <p className="rounded-lg border border-brand px-2 py-1.5 text-sm">
            {ideaSong ? ideaSong.title : idea.track_id}: {idea.why}{" "}
            {ideaSong && (
              <Button variant="ghost" size="sm" onClick={() => add(ideaSong, "music")}>
                <Plus aria-hidden /> Add
              </Button>
            )}
          </p>
        )}
        {songs === null && !error && <p className="text-xs text-muted-foreground">Loading…</p>}
        {music?.length === 0 && (
          <p className="text-xs text-muted-foreground">The campaign has no music yet. Add free music with a license with Add song below.</p>
        )}
        {songs?.map((song) => (
          <div key={song.id} className="space-y-1.5 rounded-lg border border-line p-2 text-sm">
            <div className="flex items-baseline justify-between gap-2">
              <span className="truncate font-medium">{song.title}</span>
              <span className="shrink-0 text-xs text-muted-foreground tabular-nums">
                {song.mood ?? "mood ?"}
                {song.bpm ? ` · ${song.bpm} BPM` : ""} · {time(song.duration_s)}
              </span>
            </div>
            <p className="truncate text-xs text-muted-foreground">License: {song.license ?? "none saved"}</p>
            <audio controls preload="none" src={musicFileUrl(song.id)} className="h-8 w-full" />
            {song.license ? (
              <div className="flex gap-2">
                {!isEffectSound(song.id) && (
                  <Button variant="outline" size="sm" onClick={() => add(song, "music")}>
                    <Music aria-hidden /> Add as music
                  </Button>
                )}
                <Button variant="outline" size="sm" onClick={() => add(song, "sfx")}>
                  <Zap aria-hidden /> Add as sound effect
                </Button>
              </div>
            ) : (
              <AddLicense
                song={song}
                moods={moods}
                onSaved={() => {
                  void load();
                  onLicense?.();
                }}
              />
            )}
          </div>
        ))}
      </section>

      <AddSong clipId={clipId} moods={moods} onAdded={() => void load()} />
    </div>
  );
});

/** En fil i mappen utan licens: editorn använder den först när licensen är sparad. */
function AddLicense({ song, moods, onSaved }: { song: MusicTrackInfo; moods: string[]; onSaved: () => void }) {
  const [open, setOpen] = useState(false);
  const [form, setForm] = useState({ license: "", mood: song.mood ?? moods[0] ?? "hype", bpm: song.bpm ? String(song.bpm) : "" });
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (patch: Partial<typeof form>) => setForm((f) => ({ ...f, ...patch }));

  async function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const bad = songProblem({ file: { name: song.file } as File, title: song.title, ...form });
    setProblem(bad);
    if (bad) return;
    setBusy(true);
    try {
      await updateMusic(song.id, { title: song.title, mood: form.mood, bpm: form.bpm.trim() ? Number(form.bpm) : null, license: form.license.trim() });
      onSaved();
    } catch (err) {
      setProblem(err instanceof Error ? err.message : "Could not save the license");
    } finally {
      setBusy(false);
    }
  }

  if (!open)
    return (
      <Button variant="outline" size="sm" onClick={() => setOpen(true)}>
        <Plus aria-hidden /> Add license
      </Button>
    );
  return (
    <form onSubmit={submit} noValidate className="space-y-2">
      <TextField label="License (required)" value={form.license} placeholder="For example CC0, or the license text" onChange={(license) => set({ license })} />
      <div className="grid grid-cols-2 gap-2">
        <SelectField label="Mood" value={form.mood} options={moods.map((m) => ({ value: m, label: m }))} onChange={(mood) => set({ mood })} />
        <TextField label="BPM (optional)" value={form.bpm} onChange={(bpm) => set({ bpm })} />
      </div>
      {problem && (
        <p role="alert" className="text-sm text-[#fca5a5]">
          {problem}
        </p>
      )}
      <Button type="submit" variant="outline" size="sm" disabled={busy}>
        {busy ? <Loader2 className="animate-spin" aria-hidden /> : <Upload aria-hidden />} Save license
      </Button>
    </form>
  );
}

function AddSong({ clipId, moods, onAdded }: { clipId: number; moods: string[]; onAdded: () => void }) {
  const empty: SongForm & { mood: string; source: string } = { file: null, title: "", license: "", bpm: "", mood: moods[0] ?? "hype", source: "" };
  const [form, setForm] = useState(empty);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (patch: Partial<typeof form>) => setForm((f) => ({ ...f, ...patch }));

  async function submit(e: React.FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const el = e.currentTarget;
    const bad = songProblem(form);
    setProblem(bad);
    if (bad || !form.file) return;
    const body = new FormData();
    body.set("file", form.file);
    body.set("clip_id", String(clipId));
    body.set("title", form.title.trim());
    body.set("mood", form.mood);
    body.set("license", form.license.trim());
    if (form.bpm.trim()) body.set("bpm", form.bpm.trim());
    if (form.source.trim()) body.set("source_url", form.source.trim());
    setBusy(true);
    try {
      await addMusic(body);
      el.reset(); // tömmer filfältet, som inte styrs av form
      setForm(empty);
      onAdded();
    } catch (err) {
      setProblem(err instanceof Error ? err.message : "Could not add the song");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} noValidate className="space-y-2 rounded-lg border border-line p-2">
      <h3 className="text-sm font-medium">Add song</h3>
      <Field label="Audio file">
        <input type="file" accept="audio/*" className="w-full text-sm" onChange={(e) => set({ file: e.target.files?.[0] ?? null })} />
      </Field>
      <TextField label="Title" value={form.title} onChange={(title) => set({ title })} />
      <div className="grid grid-cols-2 gap-2">
        <SelectField label="Mood" value={form.mood} options={moods.map((m) => ({ value: m, label: m }))} onChange={(mood) => set({ mood })} />
        <TextField label="BPM (optional)" value={form.bpm} onChange={(bpm) => set({ bpm })} />
      </div>
      <TextField label="License (required)" value={form.license} placeholder="For example CC0, or the license text" onChange={(license) => set({ license })} />
      <TextField label="Source link (optional)" value={form.source} onChange={(source) => set({ source })} />
      {problem && (
        <p role="alert" className="text-sm text-[#fca5a5]">
          {problem}
        </p>
      )}
      <Button type="submit" variant="outline" size="sm" disabled={busy}>
        {busy ? <Loader2 className="animate-spin" aria-hidden /> : <Upload aria-hidden />} Add song
      </Button>
    </form>
  );
}
