"use client";

import { useEffect, useState } from "react";
import { ImagePlus, Loader2, Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { listMedia, mediaUrl, uploadMedia } from "@/lib/api";
import type { MediaFile, Recipe } from "@/lib/recipe";
import { LIMITS, withMedia } from "./panelMath";
import type { Apply } from "./types";

interface Props {
  recipe: Recipe;
  apply: Apply;
  clipId: number;
  time: number;
}

export function MediaPanel({ recipe, apply, clipId, time }: Props) {
  const [files, setFiles] = useState<MediaFile[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    listMedia(clipId)
      .then(setFiles)
      .catch((err: unknown) => setError(err instanceof Error ? err.message : "Could not load the files"));
  }, [clipId]);

  async function upload(e: React.ChangeEvent<HTMLInputElement>) {
    const input = e.currentTarget;
    const file = input.files?.[0];
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      const saved = await uploadMedia(clipId, file);
      setFiles((prev) => [...(prev ?? []).filter((f) => f.src !== saved.src), saved]);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not upload the file");
    } finally {
      input.value = "";
      setBusy(false);
    }
  }

  function add(file: MediaFile) {
    const next = withMedia(recipe, file, time);
    if (next) apply(next);
    else setError(`A clip can have at most ${LIMITS.media} images and videos.`);
  }

  return (
    <div className="space-y-4">
      <label className="flex cursor-pointer items-center gap-2 rounded-lg border border-dashed border-line px-3 py-2 text-sm hover:border-brand focus-within:ring-2 focus-within:ring-brand">
        {busy ? <Loader2 className="size-4 animate-spin" aria-hidden /> : <ImagePlus className="size-4" aria-hidden />}
        Upload an image or video (png, jpg, webp, mp4, mov, webm)
        <input type="file" accept="image/png,image/jpeg,image/webp,video/mp4,video/quicktime,video/webm" className="sr-only" disabled={busy} onChange={(e) => void upload(e)} />
      </label>
      {error && (
        <p role="alert" className="text-sm text-[#fca5a5]">
          {error}
        </p>
      )}
      {files === null && !error && <p className="text-xs text-muted-foreground">Loading…</p>}
      {files?.length === 0 && <p className="text-xs text-muted-foreground">No files yet. Upload one to put it in the clip.</p>}
      <div className="grid grid-cols-2 gap-2">
        {files?.map((file) => (
          <div key={file.src} className="space-y-1 rounded-lg border border-line p-1.5">
            {file.kind === "video" ? (
              <video src={mediaUrl(file.src)} muted preload="metadata" className="aspect-video w-full rounded bg-black object-contain" />
            ) : (
              // eslint-disable-next-line @next/next/no-img-element -- filen kommer via proxyn, inte next/image
              <img src={mediaUrl(file.src)} alt="" className="aspect-video w-full rounded bg-black object-contain" />
            )}
            <p className="truncate text-xs text-muted-foreground">{file.src.split("/").pop()}</p>
            <Button variant="outline" size="sm" className="w-full" onClick={() => add(file)}>
              <Plus aria-hidden /> Add at the playhead
            </Button>
          </div>
        ))}
      </div>
    </div>
  );
}
