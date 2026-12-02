"use client";

import { useState } from "react";
import { Archive, Loader2, RotateCcw, Trash2 } from "lucide-react";
import { diskSize } from "@/components/DeleteVod";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { cleanupApi, errorText, type DeleteCampaignResult } from "@/lib/cleanupApi";
import type { CampaignProfile } from "@/lib/types";

/** archived kommer från servern (del 1). Saknas fältet räknas kampanjen som inte arkiverad. */
export type ArchiveProfile = CampaignProfile & { archived?: boolean };

export function ErrorLine({ text }: { text: string | null }) {
  if (!text) return null;
  return (
    <p role="alert" className="rounded-lg border border-[#4d1d1d] bg-[#1c0f10] px-3 py-2 text-sm text-[#fca5a5]">
      {text}
    </p>
  );
}

/** Knappen Archive på ett kort under My campaigns. Arkivet stänger av kampanjen. */
export function ArchiveButton({ busy, onClick }: { busy: boolean; onClick: () => void }) {
  return (
    <Button variant="outline" className="relative z-10 h-8 text-[13px]" disabled={busy} onClick={onClick}>
      <Archive aria-hidden />
      Archive
    </Button>
  );
}

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

function DeleteResult({ result }: { result: DeleteCampaignResult }) {
  return (
    <p role="status" className="rounded-lg border border-[#174a2a] px-3 py-2 text-sm text-good">
      {result.profile} is deleted. {plural(result.clips_deleted.length, "clip")} deleted,{" "}
      {plural(result.clips_kept.length, "clip")} with posts kept. {diskSize(result.freed_bytes)} freed. The posts, views and
      earnings are saved in {result.saved}.
    </p>
  );
}

/** Frågan före radera: vad som tas bort, vad som sparas, och kampanjens id som Robin skriver. */
function DeleteCampaignDialog({ profile: p, onClose, onDone }: { profile: ArchiveProfile; onClose: () => void; onDone: (r: DeleteCampaignResult) => void }) {
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function remove() {
    setBusy(true);
    setError(null);
    try {
      onDone(await cleanupApi.deleteCampaign(p.name));
    } catch (err) {
      setError(errorText(err, "Could not delete the campaign"));
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(next) => !next && !busy && onClose()}>
      <DialogContent className="gap-4 p-5 sm:max-w-md">
        <div>
          <DialogTitle className="text-lg font-semibold">Delete {p.streamer || p.name}?</DialogTitle>
          <DialogDescription className="mt-1">This cannot be undone.</DialogDescription>
        </div>
        <div className="space-y-1.5 text-sm">
          <p className="font-medium">Deleted</p>
          <ul className="list-disc space-y-1 pl-5 text-muted-foreground">
            <li>The campaign profile and its settings.</li>
            <li>Clips without posts, with their files.</li>
            <li>The runs and the VOD files, unless another campaign uses them.</li>
            <li>The files of clips with posts. Their row stays.</li>
          </ul>
          <p className="pt-2 font-medium">Saved</p>
          <ul className="list-disc space-y-1 pl-5 text-muted-foreground">
            <li>The posts, the views and the earnings, with the campaign&apos;s payment rules.</li>
          </ul>
        </div>
        <label className="block space-y-1.5 text-sm">
          <span>
            Type <span className="font-mono">{p.name}</span> to delete
          </span>
          <input
            value={typed}
            onChange={(e) => setTyped(e.target.value)}
            disabled={busy}
            autoComplete="off"
            spellCheck={false}
            className="h-9 w-full rounded-lg border border-line bg-background px-2.5 font-mono text-sm outline-none focus:border-brand"
          />
        </label>
        <ErrorLine text={error} />
        <div className="flex flex-wrap justify-end gap-2">
          <Button variant="outline" className="h-9" onClick={onClose} disabled={busy}>
            No, keep it
          </Button>
          <Button variant="destructive" className="h-9" onClick={remove} disabled={busy || typed !== p.name}>
            {busy && <Loader2 className="animate-spin" aria-hidden />}
            Yes, delete the campaign
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

function ArchivedCard({ profile: p, onRestore, onDeleted }: { profile: ArchiveProfile; onRestore: () => Promise<void>; onDeleted: (r: DeleteCampaignResult) => void }) {
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function restore() {
    setBusy(true);
    setError(null);
    try {
      await onRestore();
    } catch (err) {
      setError(errorText(err, "Could not restore the campaign"));
      setBusy(false);
    }
  }

  return (
    <div data-campaign={p.name} className="space-y-3 rounded-2xl border border-dashed border-line p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="text-lg font-semibold">{p.streamer || p.name}</h2>
          <p className="text-sm break-words text-muted-foreground">{p.campaign}</p>
        </div>
        <div className="flex gap-2">
          <Button variant="outline" className="h-8 text-[13px]" disabled={busy} onClick={restore}>
            <RotateCcw aria-hidden />
            Restore
          </Button>
          <Button variant="destructive" className="h-8 text-[13px]" disabled={busy} onClick={() => setOpen(true)}>
            <Trash2 aria-hidden />
            Delete
          </Button>
        </div>
      </div>
      <p className="text-sm text-muted-foreground">Archived and turned off. Restore keeps it turned off.</p>
      <ErrorLine text={error} />
      {open && <DeleteCampaignDialog profile={p} onClose={() => setOpen(false)} onDone={onDeleted} />}
    </div>
  );
}

/** Fliken Archive: arkiverade kampanjer med Restore och Delete. */
export function CampaignArchive({ profiles, onRestore, onDeleted }: {
  profiles: ArchiveProfile[];
  onRestore: (p: ArchiveProfile) => Promise<void>;
  onDeleted: (name: string) => void;
}) {
  const [result, setResult] = useState<DeleteCampaignResult | null>(null);
  return (
    <>
      <p className="max-w-[760px] text-muted-foreground">
        An archived campaign is turned off and hidden in the app. Restore it to use it again, or delete it for good.
      </p>
      {result && (
        <div className="mt-4 max-w-[760px]">
          <DeleteResult result={result} />
        </div>
      )}
      {profiles.length === 0 && (
        <p className="mt-6 rounded-2xl border border-dashed border-line px-4 py-10 text-center text-sm text-muted-foreground">
          No archived campaigns.
        </p>
      )}
      <div className="mt-6 grid items-start gap-4 lg:grid-cols-2">
        {profiles.map((p) => (
          <ArchivedCard
            key={p.name}
            profile={p}
            onRestore={() => onRestore(p)}
            onDeleted={(r) => {
              setResult(r);
              onDeleted(p.name);
            }}
          />
        ))}
      </div>
    </>
  );
}
