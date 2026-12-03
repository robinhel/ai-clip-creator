"use client";

import { useState } from "react";
import { ExternalLink, Loader2, RotateCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { ViralClip } from "@/lib/types";
import { type Busy, CARD, Empty, num, Section, SOURCES } from "./shared";

/** GET /taste ger recreated: true på ett toppklipp som redan har ett eget klipp (anteckningen Förebild:). */
export type Outlier = ViralClip & { recreated?: boolean };

const clock = (s: number) => `${Math.floor(s / 3600)}:${String(Math.floor((s % 3600) / 60)).padStart(2, "0")}:${String(Math.floor(s % 60)).padStart(2, "0")}`;

/** Visningarna i fältet: undefined när fältet är tomt, null när det inte är ett heltal 0 eller mer. */
function parseViews(text: string): number | null | undefined {
  if (text.trim() === "") return undefined;
  const n = Number(text);
  return Number.isInteger(n) && n >= 0 ? n : null;
}

/** Källa, skapare och platsen i originalströmmen. */
function whereText(c: ViralClip): string {
  const place = c.location ? `${c.location.vod_id} at ${clock(c.location.start_s)}` : "not found in the stream";
  return [SOURCES[c.source] ?? c.source, c.creator, place].filter(Boolean).join(" · ");
}

/** Visningar och visningar per dag. */
function viewsText(c: ViralClip): string {
  const views = c.views != null ? `${num.format(c.views)} views` : "views unknown";
  return c.views_per_day != null ? `${views} · ${num.format(Math.round(c.views_per_day))}/day` : views;
}

/** Virala klipp i nischen: lägg till en länk och listan med avvikare. */
export function ViralClips({
  clips,
  busy,
  blocked,
  busyUrl,
  onAdd,
  onRecreate,
}: {
  clips: Outlier[];
  busy: Busy;
  blocked: boolean;
  busyUrl: string | null;
  onAdd: (url: string, views?: number) => Promise<boolean>;
  onRecreate: (url: string) => void;
}) {
  return (
    <Section
      id="viral"
      title="Viral clips in the niche"
      hint="The clips the rules come from. Outliers got far more views than the streamer's normal clips."
    >
      <div className={CARD}>
        <h3 className="mb-2 text-[13px] font-medium">Add a viral clip by link</h3>
        <LinkForm busy={busy} blocked={blocked} onAdd={onAdd} />
      </div>
      <h3 className="mt-5 mb-2 text-[13px] font-medium">Outliers</h3>
      <Outliers clips={clips} blocked={blocked} busyUrl={busyUrl} onRecreate={onRecreate} />
    </Section>
  );
}

/** Fält för en egen länk och visningarna. Fälten töms när klippet är tillagt. */
function LinkForm({ busy, blocked, onAdd }: { busy: Busy; blocked: boolean; onAdd: (url: string, views?: number) => Promise<boolean> }) {
  const [url, setUrl] = useState("");
  const [views, setViews] = useState("");
  const viewCount = parseViews(views);
  const badViews = viewCount === null;

  async function add() {
    if (await onAdd(url.trim(), viewCount ?? undefined)) {
      setUrl("");
      setViews("");
    }
  }

  return (
    <form
      className="flex flex-wrap items-end gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        if (url.trim() && !badViews) void add();
      }}
    >
      <label className="block space-y-1">
        <span className="block text-[13px] text-muted-foreground">Link to a viral clip</span>
        <Input value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://www.tiktok.com/@…" className="w-80 max-w-full" />
      </label>
      <label className="block space-y-1">
        <span className="block text-[13px] text-muted-foreground">Views (optional)</span>
        <Input value={views} onChange={(e) => setViews(e.target.value)} inputMode="numeric" className="w-32" aria-invalid={badViews} />
      </label>
      <Button type="submit" variant="outline" disabled={blocked || !url.trim() || badViews}>
        {busy === "link" && <Loader2 className="animate-spin" aria-hidden />}
        Add
      </Button>
    </form>
  );
}

/** Avvikarna: titel, källa, visningar, visningar per dag, outlier och platsen i strömmen. Ett klipp med plats i
 * strömmen har knappen Recreate, som gör ett eget klipp ur VOD:en; Recreated när det redan finns. */
function Outliers({
  clips,
  blocked,
  busyUrl,
  onRecreate,
}: {
  clips: Outlier[];
  blocked: boolean;
  busyUrl: string | null;
  onRecreate: (url: string) => void;
}) {
  if (clips.length === 0) return <Empty>No viral clips yet. Press Fetch viral clips, or add a link.</Empty>;
  return (
    <ol className="divide-y divide-line rounded-[10px] border border-line bg-panel">
      {clips.map((c) => (
        <li key={c.id} className="flex flex-wrap items-center justify-between gap-x-6 gap-y-1 px-4 py-3 text-sm" data-viral={c.id}>
          <div className="min-w-0 space-y-0.5">
            <a href={c.url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 font-medium hover:underline">
              <span className="truncate">{c.title || c.url}</span> <ExternalLink className="size-3 shrink-0" aria-hidden />
            </a>
            <p className="text-xs text-muted-foreground">{whereText(c)}</p>
          </div>
          <div className="flex shrink-0 items-center gap-3 text-xs text-muted-foreground">
            <span>
              {viewsText(c)}
              {c.outlier != null && <span className="ml-2 font-semibold text-foreground">{c.outlier.toFixed(1)}x normal</span>}
            </span>
            {c.recreated ? (
              <span className="font-medium text-foreground">Recreated</span>
            ) : (
              c.location && (
                <Button size="sm" variant="outline" disabled={blocked} onClick={() => onRecreate(c.url)}>
                  {busyUrl === c.url ? <Loader2 className="animate-spin" aria-hidden /> : <RotateCw aria-hidden />}
                  Recreate
                </Button>
              )
            )}
          </div>
        </li>
      ))}
    </ol>
  );
}
