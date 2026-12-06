"use client";

import { useRef, useState } from "react";
import { Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { hms, parseTime } from "@/lib/moments";
import type { Moment } from "@/lib/types";

const field = "h-9 rounded-lg border border-line bg-panel px-3 text-sm outline-none placeholder:text-muted-foreground focus:border-brand";

/** Panelen för ett eget ögonblick: spelaren över hela VOD:en, start och slut, och en rubrik. */
export function AddMoment({
  runId,
  vodId,
  hasVideo,
  onAdded,
  onClose,
}: {
  runId: number;
  vodId: string;
  /** VOD-filen finns kvar. Utan den visas bara tidsfälten. */
  hasVideo: boolean;
  onAdded: (moment: Moment) => void;
  onClose: () => void;
}) {
  const video = useRef<HTMLVideoElement>(null);
  const [videoOk, setVideoOk] = useState(hasVideo);
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [title, setTitle] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const here = (set: (t: string) => void) => () => video.current && set(hms(video.current.currentTime));

  async function save() {
    const start_s = parseTime(start);
    const end_s = parseTime(end);
    if (start_s == null || end_s == null) return setError("Write the start and the end as m:ss or h:mm:ss.");
    if (end_s <= start_s) return setError("The end must come after the start.");
    setBusy(true);
    setError(null);
    try {
      onAdded(await api.campaign.runs.addMoment(runId, { start_s, end_s, ...(title.trim() && { title: title.trim() }) }));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save the moment. Try again.");
      setBusy(false);
    }
  }

  return (
    <section aria-label="Add moment" className="mb-4 rounded-2xl border border-line p-4">
      {videoOk && (
        <video
          ref={video}
          src={api.campaign.materialVideoUrl(vodId)}
          controls
          playsInline
          preload="metadata"
          aria-label="The whole stream"
          onError={() => setVideoOk(false)}
          className="mb-3 aspect-video w-full max-w-2xl rounded-xl bg-black"
        />
      )}
      <form
        className="flex flex-wrap items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <label className="flex flex-col gap-1 text-xs text-muted-foreground">
          Start
          <input aria-label="Start time" value={start} onChange={(e) => setStart(e.target.value)} placeholder="1:02:03" className={`${field} w-28`} />
        </label>
        {videoOk && (
          <Button type="button" variant="outline" onClick={here(setStart)}>
            Start here
          </Button>
        )}
        <label className="flex flex-col gap-1 text-xs text-muted-foreground">
          End
          <input aria-label="End time" value={end} onChange={(e) => setEnd(e.target.value)} placeholder="1:02:48" className={`${field} w-28`} />
        </label>
        {videoOk && (
          <Button type="button" variant="outline" onClick={here(setEnd)}>
            End here
          </Button>
        )}
        <label className="flex min-w-48 flex-1 flex-col gap-1 text-xs text-muted-foreground">
          Title (optional)
          <input aria-label="Title" value={title} onChange={(e) => setTitle(e.target.value)} className={field} />
        </label>
        <Button type="submit" disabled={busy}>
          {busy && <Loader2 className="animate-spin" aria-hidden />}
          Save moment
        </Button>
        <Button type="button" variant="ghost" onClick={onClose}>
          Cancel
        </Button>
      </form>
      {error && (
        <p role="alert" className="mt-2 text-sm text-bad">
          {error}
        </p>
      )}
    </section>
  );
}
