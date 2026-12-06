"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { api, getEdit, getPresets, startEditing } from "@/lib/api";
import type { PresetList } from "@/lib/recipe";
import type { CampaignClip, ClipEditInfo } from "@/lib/types";
import { Workspace } from "./Workspace";

type Loaded = { info: ClipEditInfo; presets: PresetList; canOpen: boolean };

/** Samma som servern tillåter för POST /editing: To review eller Ready to post, inte versioner eller virala format. */
const canOpen = (clip: CampaignClip | undefined) =>
  !!clip && ["renderad", "underkand", "godkand"].includes(clip.status) && !clip.version_of && !clip.viral_format?.trim();

/** Hämtar klippet, receptet och mallarna. Utan recept kan klippet flyttas till Editing härifrån. */
export function EditorClient({ id }: { id: number }) {
  const [data, setData] = useState<Loaded | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setError(null);
    try {
      const [info, presets] = await Promise.all([getEdit(id), getPresets()]);
      // Utan recept: klippets status avgör om det går att öppna i editorn (GET /edit har ingen status).
      const clip = info.recipe ? undefined : (await api.campaign.clips.list()).find((c) => c.id === id);
      setData({ info, presets, canOpen: canOpen(clip) });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load the clip");
    }
  }, [id]);

  useEffect(() => {
    // Första hämtningen när sidan öppnas; load sätter tillståndet först när svaret kommer.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load();
  }, [load]);

  async function start() {
    setBusy(true);
    try {
      await startEditing(id);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not open the clip in the editor");
    } finally {
      setBusy(false);
    }
  }

  if (error) {
    return (
      <main className="space-y-3 p-8">
        <p role="alert" className="text-sm text-[#fca5a5]">
          {error}
        </p>
        <Button variant="outline" onClick={() => void load()}>
          Try again
        </Button>
      </main>
    );
  }
  if (!data) {
    return (
      <main className="flex items-center gap-2 p-8 text-sm text-muted-foreground">
        <Loader2 className="size-4 animate-spin" aria-hidden /> Loading the editor...
      </main>
    );
  }
  const { info, presets } = data;
  if (!info.recipe || !info.check) {
    return (
      <main className="space-y-3 p-8">
        <h1 className="text-lg font-semibold">{info.title}</h1>
        <p className="text-sm text-muted-foreground">This clip is not in Editing.</p>
        <div className="flex gap-2">
          {data.canOpen && (
            <Button onClick={() => void start()} disabled={busy}>
              {busy && <Loader2 className="animate-spin" aria-hidden />}
              Open in editor
            </Button>
          )}
          <Link href="/queue" className="inline-flex h-8 items-center px-2.5 text-sm underline-offset-4 hover:underline">
            Back to the queue
          </Link>
        </div>
      </main>
    );
  }
  return (
    <Workspace
      key={info.recipe.clip_id}
      id={id}
      title={info.title}
      initial={{ recipe: info.recipe, check: info.check, advice: info.advice ?? [] }}
      presets={presets}
      headlineShown={info.headline_shown ?? true}
    />
  );
}
