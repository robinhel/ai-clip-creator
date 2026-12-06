"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { Loader2, Undo2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { NativeSelect } from "@/components/ui/native-select";
import { scoreTone } from "@/components/ClipResultRow";
import { WinnerCard } from "@/components/learning/OwnWinners";
import { api, applyTemplate, listEditing, listTemplates, stopEditing } from "@/lib/api";
import type { EditingItem, EditTemplate } from "@/lib/recipe";
import type { CampaignClip, FastWinner } from "@/lib/types";
import { clock, cn, SUMMARY_CHANGED } from "@/lib/utils";

const STATE_LABEL: Record<EditingItem["state"], string> = {
  not_opened: "Not opened",
  started: "Started",
  rendering: "Rendering",
};

/** Fliken Editing: ett kort per klipp i editorn. clips: kön, för klippets bild (poster_url). onChanged: läs om kön. */
export function EditingList({ profile, clips, onChanged }: { profile: string; clips: CampaignClip[]; onChanged: () => void }) {
  const [items, setItems] = useState<EditingItem[] | null>(null);
  const [templates, setTemplates] = useState<EditTemplate[] | null>(null);
  const [template, setTemplate] = useState("");
  const [selected, setSelected] = useState<number[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [winners, setWinners] = useState<FastWinner[]>([]);

  const load = useCallback(() => {
    listEditing(profile)
      .then(setItems)
      .catch((err) => setError(err instanceof Error ? err.message : "Could not load the clips in Editing"));
    // Vinnarna är ett tillägg: utan svar visas ingen del Winners
    api.campaign
      .fastWinners(profile)
      .then(setWinners)
      .catch(() => setWinners([]));
  }, [profile]);
  useEffect(load, [load]);

  async function run(action: () => Promise<unknown>, done: string) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await action();
      setNotice(done);
      load();
      onChanged();
      window.dispatchEvent(new Event(SUMMARY_CHANGED));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong. Try again.");
    } finally {
      setBusy(false);
    }
  }

  async function showTemplates() {
    setError(null);
    try {
      const list = await listTemplates();
      setTemplates(list);
      setTemplate(String(list[0]?.id ?? ""));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load the templates");
    }
  }

  const toggle = (id: number) => setSelected((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]));
  const shown = items?.filter((item) => selected.includes(item.clip_id)).map((item) => item.clip_id) ?? [];
  const poster = (id: number) => {
    const clip = clips.find((c) => c.id === id);
    return clip && api.campaign.posterUrl(clip);
  };

  if (!items) {
    return error ? (
      <p role="alert" className="mt-4 text-sm text-bad">
        {error}
      </p>
    ) : (
      <p className="mt-4 text-sm text-muted-foreground">Loading…</p>
    );
  }

  return (
    <section aria-label="Editing" className="mt-4">
      {winners.length > 0 && (
        <div aria-label="Winners" className="mb-6">
          <h2 className="text-sm font-semibold">Winners</h2>
          <p className="text-xs text-muted-foreground">Your posts that got views at least twice as fast as the campaign median.</p>
          <ul className="mt-2 grid grid-cols-[repeat(auto-fill,minmax(220px,1fr))] gap-3">
            {winners.map((w) => (
              <WinnerCard key={w.clip_id} winner={w}>
                <Button
                  size="sm"
                  variant="outline"
                  className="mt-1 self-start"
                  disabled={busy}
                  onClick={() => run(() => api.campaign.clips.variants(w.clip_id, 1), "Making 1 variant. It shows up in To review.")}
                >
                  Make variant
                </Button>
              </WinnerCard>
            ))}
          </ul>
        </div>
      )}
      {items.length > 0 && (
        <div className="flex flex-wrap items-center gap-2 text-sm">
          {templates === null ? (
            <Button size="sm" variant="outline" disabled={busy || shown.length === 0} onClick={showTemplates}>
              Apply template
            </Button>
          ) : templates.length === 0 ? (
            <span className="text-muted-foreground">No templates yet. Save one in the editor.</span>
          ) : (
            <>
              <NativeSelect aria-label="Template" value={template} onChange={(e) => setTemplate(e.target.value)} className="w-56">
                {templates.map((t) => (
                  <option key={t.id} value={t.id}>
                    {t.name}
                  </option>
                ))}
              </NativeSelect>
              <Button
                size="sm"
                disabled={busy || shown.length === 0 || !template}
                onClick={() =>
                  run(() => applyTemplate(Number(template), shown), `The template is applied to ${shown.length} clip${shown.length === 1 ? "" : "s"}.`)
                }
              >
                {busy && <Loader2 className="animate-spin" aria-hidden />}
                Apply to {shown.length} selected
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setTemplates(null)}>
                Cancel
              </Button>
            </>
          )}
          <span className="text-muted-foreground">{shown.length} selected</span>
        </div>
      )}
      {error && (
        <p role="alert" className="mt-2 text-sm text-bad">
          {error}
        </p>
      )}
      {notice && (
        <p role="status" className="mt-2 text-sm text-good">
          {notice}
        </p>
      )}

      {items.length === 0 ? (
        <div className="mt-4 rounded-2xl border border-dashed border-line px-4 py-8 text-center text-sm text-muted-foreground">
          No clips in Editing. Press Open in editor on a clip in To review or Ready to post.
        </div>
      ) : (
        <ul className="mt-3 grid grid-cols-[repeat(auto-fill,minmax(180px,1fr))] gap-3">
          {items.map((item) => {
            const src = poster(item.clip_id);
            return (
              <li key={item.clip_id} className="flex flex-col overflow-hidden rounded-xl border border-line bg-panel">
                <Link href={`/edit/${item.clip_id}`} className="group block" aria-label={`Open ${item.title} in the editor`}>
                  <div className="relative aspect-[9/16] w-full bg-black">
                    {src && (
                      // eslint-disable-next-line @next/next/no-img-element
                      <img src={src} alt="" className="h-full w-full object-cover transition-opacity group-hover:opacity-80" />
                    )}
                    <span className="absolute top-2 right-2 rounded-md bg-black/70 px-1.5 text-xs tabular-nums">{item.length_s == null ? "–" : clock(item.length_s)}</span>
                    <span className="absolute bottom-2 left-2 rounded-md bg-black/70 px-1.5 text-xs">{STATE_LABEL[item.state]}</span>
                  </div>
                  <p className="truncate px-3 pt-2 text-sm font-medium group-hover:underline">{item.title}</p>
                </Link>
                <div className="flex items-center justify-between gap-2 px-3 py-2 text-xs">
                  <label className="flex cursor-pointer items-center gap-1.5">
                    <input
                      type="checkbox"
                      checked={selected.includes(item.clip_id)}
                      onChange={() => toggle(item.clip_id)}
                      className="size-4 accent-[var(--brand,#7c5cff)]"
                      aria-label={`Select ${item.title}`}
                    />
                    Select
                  </label>
                  <span className={cn("tabular-nums", scoreTone(item.score))}>{item.score ?? "–"}</span>
                </div>
                <Button
                  size="sm"
                  variant="ghost"
                  className="mx-2 mb-2"
                  disabled={busy || item.state === "rendering"}
                  onClick={() => {
                    if (window.confirm("Your edits in the editor will be lost.")) void run(() => stopEditing(item.clip_id), `${item.title} is in To review again.`);
                  }}
                >
                  <Undo2 aria-hidden />
                  Back to review
                </Button>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
