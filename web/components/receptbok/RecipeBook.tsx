"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { NativeSelect } from "@/components/ui/native-select";
import { Textarea } from "@/components/ui/textarea";
import { Alert, CARD, Empty, message, Section } from "@/components/learning/shared";
import { api } from "@/lib/api";
import { GENRES } from "@/lib/genre";
import { checkFiles, parseLinks } from "@/lib/receptbok";
import { receptbokApi } from "@/lib/receptbokApi";
import { pollWhileVisible } from "@/lib/poll";
import { runningCampaigns } from "@/lib/selectedCampaign";
import type { BookList, CampaignProfile, Genre } from "@/lib/types";
import { RecipeCard, UPLOAD_ID } from "./RecipeCard";

const label = "block text-[13px] text-muted-foreground";

/** Sidan Recipe book: formuläret för 1 till 5 klipp och recepten som kort. */
export function RecipeBook({ initialProfile }: { initialProfile: string }) {
  const [campaigns, setCampaigns] = useState<CampaignProfile[]>([]);
  const [profile, setProfile] = useState(initialProfile);
  const [genre, setGenre] = useState<Genre | "">("");
  const [links, setLinks] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [book, setBook] = useState<BookList | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);

  const choice = { profile: profile || null, genre: profile ? null : genre || null };
  const load = useCallback(
    () =>
      receptbokApi
        .list(choice)
        .then(setBook)
        .catch((err) => setError(message(err))),
    [profile, genre]
  );

  useEffect(() => {
    api.campaign.profiles().then((p) => setCampaigns(runningCampaigns(p)), () => setCampaigns([]));
  }, []);
  useEffect(() => void load(), [load]);
  const running = book?.running ?? false;
  useEffect(() => (running ? pollWhileVisible(() => void load(), 5_000) : undefined), [running, load]);

  async function analyze() {
    setError(null);
    const problem = files.length ? checkFiles(files) : null;
    const parsed = files.length ? null : parseLinks(links);
    if (problem || (parsed && "error" in parsed)) return setError(problem ?? (parsed as { error: string }).error);
    setSending(true);
    try {
      if (files.length) await receptbokApi.upload(files, choice.profile, choice.genre);
      else await receptbokApi.analyze({ urls: (parsed as { urls: string[] }).urls, ...choice });
      setLinks("");
      setFiles([]);
      if (fileInput.current) fileInput.current.value = "";
      await load();
      setBook((b) => b && { ...b, running: true });
    } catch (err) {
      setError(message(err));
    } finally {
      setSending(false);
    }
  }

  const step = book?.recipes.find((r) => r.status === "running")?.step;
  const busy = sending || running;

  return (
    <main className="w-full max-w-[1180px] space-y-8 px-4 py-9 sm:px-6 md:px-11">
      <div>
        <h1 className="text-3xl font-bold tracking-tight">Recipe book</h1>
        <p className="mt-1.5 text-muted-foreground">
          Paste links to 1 to 5 popular clips, or upload the files. The app reads how they are built and saves the recipe.
          The clips are only analysed. Nothing from them ends up in your clips.
        </p>
      </div>

      <form
        className={`${CARD} space-y-4`}
        onSubmit={(e) => {
          e.preventDefault();
          if (!busy) void analyze();
        }}
      >
        <label className="block space-y-1">
          <span className={label}>Links, one per line (TikTok, YouTube or Instagram)</span>
          <Textarea value={links} onChange={(e) => setLinks(e.target.value)} rows={4} placeholder="https://www.tiktok.com/@…" disabled={files.length > 0} />
        </label>
        <label id={UPLOAD_ID} className="block space-y-1">
          <span className={label}>Or upload 1 to 5 video files (at most 100 MB each)</span>
          <input
            ref={fileInput}
            type="file"
            accept="video/*"
            multiple
            onChange={(e) => setFiles(Array.from(e.target.files ?? []))}
            className="block text-sm file:mr-3 file:rounded-md file:border file:border-line file:bg-transparent file:px-3 file:py-1 file:text-sm"
          />
        </label>
        <div className="flex flex-wrap items-end gap-3">
          <label className="block space-y-1">
            <span className={label}>Campaign</span>
            <NativeSelect value={profile} onChange={(e) => setProfile(e.target.value)} className="w-56">
              <option value="">No campaign</option>
              {campaigns.map((c) => (
                <option key={c.name} value={c.name}>
                  {c.campaign || c.name}
                </option>
              ))}
            </NativeSelect>
          </label>
          {!profile && (
            <label className="block space-y-1">
              <span className={label}>Genre</span>
              <NativeSelect value={genre} onChange={(e) => setGenre(e.target.value as Genre | "")} className="w-48">
                {GENRES.map((g) => (
                  <option key={g.id ?? ""} value={g.id ?? ""}>
                    {g.label}
                  </option>
                ))}
              </NativeSelect>
            </label>
          )}
          <Button type="submit" disabled={busy}>
            {busy && <Loader2 className="animate-spin" aria-hidden />}
            Analyze
          </Button>
        </div>
        {running && (
          <p role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
            <Loader2 className="size-4 animate-spin" aria-hidden /> {step || "Working…"} This can take several minutes.
          </p>
        )}
        {error && <Alert>{error}</Alert>}
      </form>

      <Section title="Recipes" hint="Newest first, for the chosen campaign or genre.">
        {book === null ? (
          !error && <Empty>Loading…</Empty>
        ) : book.recipes.length === 0 ? (
          <Empty>No recipes yet. Analyze a few clips above.</Empty>
        ) : (
          <ol className="space-y-4">
            {book.recipes.map((r) => (
              <li key={r.id}>
                <RecipeCard recipe={r} campaigns={campaigns} />
              </li>
            ))}
          </ol>
        )}
      </Section>
    </main>
  );
}
