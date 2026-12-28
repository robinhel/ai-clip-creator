"use client";

import { useEffect, useState } from "react";
import { ImagePlus, Loader2 } from "lucide-react";
import { api, listBackgrounds, uploadBackground } from "@/lib/api";
import type { BackgroundFile, Recipe } from "@/lib/recipe";
import { cn } from "@/lib/utils";
import { chosenBackground } from "./editorMath";
import type { Apply } from "./types";

/** Läget split: vilken video ur biblioteket som går i undre halvan. Biblioteket är gemensamt för alla klipp. */
export function BackgroundPicker({ recipe, apply }: { recipe: Recipe; apply: Apply }) {
  const [files, setFiles] = useState<BackgroundFile[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const chosen = chosenBackground(files ?? [], recipe.layout.background);

  useEffect(() => {
    listBackgrounds()
      .then(setFiles)
      .catch((err: unknown) => setError(err instanceof Error ? err.message : "Could not load the background videos"));
  }, []);

  async function upload(e: React.ChangeEvent<HTMLInputElement>) {
    const input = e.currentTarget;
    const file = input.files?.[0];
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      const saved = await uploadBackground(file);
      setFiles((prev) => [...(prev ?? []).filter((f) => f.file !== saved.file), saved]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not upload the file");
    } finally {
      input.value = "";
      setBusy(false);
    }
  }

  return (
    <div className="space-y-2 border-t border-line pt-3">
      <h3 className="text-sm font-medium">Background video</h3>
      {error && (
        <p role="alert" className="text-sm text-[#fca5a5]">
          {error}
        </p>
      )}
      {files === null && !error && <p className="text-xs text-muted-foreground">Loading…</p>}
      {files?.length === 0 && <p className="text-xs text-muted-foreground">No background videos yet. Upload one to use split screen.</p>}
      <div className="grid grid-cols-3 gap-1.5">
        {files?.map((file) => (
          <button
            key={file.file}
            type="button"
            title={file.title}
            aria-pressed={file === chosen}
            onClick={() => apply({ ...recipe, layout: { ...recipe.layout, background: file.file } })}
            className={cn(
              "overflow-hidden rounded border border-line text-left outline-none hover:border-brand focus-visible:ring-2 focus-visible:ring-brand",
              file === chosen && "border-brand ring-1 ring-brand"
            )}
          >
            <video src={api.campaign.proxied(file.url)} muted playsInline preload="metadata" className="aspect-square w-full bg-black object-cover" />
            <span className="block truncate px-1 py-0.5 text-xs text-muted-foreground">{file.title}</span>
          </button>
        ))}
      </div>
      <label className="flex cursor-pointer items-center gap-2 rounded-lg border border-dashed border-line px-3 py-2 text-sm hover:border-brand focus-within:ring-2 focus-within:ring-brand">
        {busy ? <Loader2 className="size-4 animate-spin" aria-hidden /> : <ImagePlus className="size-4" aria-hidden />}
        Upload a video (mp4, mov, webm)
        <input type="file" accept="video/mp4,video/quicktime,video/webm" className="sr-only" disabled={busy} onChange={(e) => void upload(e)} />
      </label>
      <p className="text-xs text-warn">
        Only add video you have the rights to use. Game footage from Subway Surfers or Minecraft usually needs written permission.
      </p>
      <p className="text-xs text-muted-foreground">You can also put files in the folder bakgrunder. The sound is never used.</p>
    </div>
  );
}
