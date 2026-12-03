"use client";

import { useState } from "react";
import { Loader2, Trash2 } from "lucide-react";
import { ErrorLine } from "@/components/CampaignArchive";
import { diskSize } from "@/components/DeleteVod";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { CleanupError, cleanupApi, type BlockedPost, type DeleteRunResult } from "@/lib/cleanupApi";

/** Posterna som stoppar, med länk. */
export function Posts({ posts }: { posts: BlockedPost[] }) {
  if (posts.length === 0) return null;
  return (
    <ul className="list-disc space-y-1 pl-5 text-sm text-muted-foreground">
      {posts.map((p) => (
        <li key={p.id}>
          {p.platform} {p.account}, {p.status}
          {p.views != null && `, ${p.views} views`}
          {p.url && (
            <>
              {" "}
              <a href={p.url} target="_blank" rel="noreferrer" className="underline underline-offset-4 hover:text-foreground">
                Open
              </a>
            </>
          )}
        </li>
      ))}
    </ul>
  );
}

function DeleteRunDialog({ runId, onClose, onDone }: { runId: number; onClose: () => void; onDone: (r: DeleteRunResult) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<CleanupError | Error | null>(null);

  async function remove() {
    setBusy(true);
    setError(null);
    try {
      onDone(await cleanupApi.deleteRun(runId));
    } catch (err) {
      setError(err instanceof Error ? err : new Error("Could not delete the run"));
      setBusy(false);
    }
  }

  // Bara 409 betyder att körningen inte får raderas. Andra fel går att försöka igen.
  const blocked = error instanceof CleanupError && error.status === 409 ? error : null;
  return (
    <Dialog open onOpenChange={(next) => !next && !busy && onClose()}>
      <DialogContent className="gap-4 p-5 sm:max-w-md">
        <div>
          <DialogTitle className="text-lg font-semibold">Delete the run?</DialogTitle>
          <DialogDescription className="mt-1">This cannot be undone.</DialogDescription>
        </div>
        <ul className="list-disc space-y-1.5 pl-5 text-sm text-muted-foreground">
          <li>The run, its clips and their files are deleted.</li>
          <li>The VOD file is deleted, unless another run uses it.</li>
          <li>A run with posted clips cannot be deleted.</li>
        </ul>
        <ErrorLine text={error?.message ?? null} />
        {blocked && blocked.reasons.length > 0 && (
          <ul className="list-disc space-y-1 pl-5 text-sm text-warn">
            {blocked.reasons.map((r) => (
              <li key={r}>{r}</li>
            ))}
          </ul>
        )}
        {blocked && blocked.posts.length > 0 && (
          <div className="space-y-1">
            <p className="text-sm font-medium">Blocked by these posts</p>
            <Posts posts={blocked.posts} />
          </div>
        )}
        <div className="flex flex-wrap justify-end gap-2">
          <Button variant="outline" className="h-9" onClick={onClose} disabled={busy}>
            No, keep it
          </Button>
          <Button variant="destructive" className="h-9" onClick={remove} disabled={busy || Boolean(blocked)}>
            {busy && <Loader2 className="animate-spin" aria-hidden />}
            Yes, delete the run
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

/** Knappen Delete run på projektkortet. Frågar först. Visas inte medan körningen pågår. */
export function DeleteRun({ runId }: { runId: number }) {
  const [open, setOpen] = useState(false);
  const [done, setDone] = useState<DeleteRunResult | null>(null);

  if (done) {
    const n = done.clips_deleted.length;
    return (
      <p role="status" className="text-[13px] text-good">
        The run is deleted, with {n} {n === 1 ? "clip" : "clips"}. {done.freed_bytes ? `${diskSize(done.freed_bytes)} freed.` : ""}
      </p>
    );
  }
  return (
    <>
      <Button variant="outline" className="h-7 text-[13px]" onClick={() => setOpen(true)}>
        <Trash2 aria-hidden />
        Delete run
      </Button>
      {open && (
        <DeleteRunDialog
          runId={runId}
          onClose={() => setOpen(false)}
          onDone={(r) => {
            setDone(r);
            setOpen(false);
          }}
        />
      )}
    </>
  );
}
