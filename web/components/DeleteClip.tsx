"use client";

import { useState } from "react";
import { Loader2, Trash2 } from "lucide-react";
import { ErrorLine } from "@/components/CampaignArchive";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { CleanupError, cleanupApi } from "@/lib/cleanupApi";

function DeleteClipDialog({ clipId, onClose, onDone }: { clipId: number; onClose: () => void; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Error | null>(null);

  async function remove() {
    setBusy(true);
    setError(null);
    try {
      await cleanupApi.deleteClip(clipId);
      onDone();
    } catch (err) {
      setError(err instanceof Error ? err : new Error("Could not delete the clip"));
      setBusy(false);
    }
  }

  // Bara 409 betyder att klippet inte får raderas. Andra fel går att försöka igen.
  const blocked = error instanceof CleanupError && error.status === 409 ? error : null;
  return (
    <Dialog open onOpenChange={(next) => !next && !busy && onClose()}>
      <DialogContent className="gap-4 p-5 sm:max-w-md">
        <div>
          <DialogTitle className="text-lg font-semibold">Delete the clip?</DialogTitle>
          <DialogDescription className="mt-1">The clip and its files are deleted. This cannot be undone.</DialogDescription>
        </div>
        <p className="text-sm text-muted-foreground">A clip with posts cannot be deleted.</p>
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
            <p className="text-sm font-medium">The clip has these posts</p>
            <ul className="list-disc space-y-1 pl-5 text-sm text-muted-foreground">
              {blocked.posts.map((p) => (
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
          </div>
        )}
        <div className="flex flex-wrap justify-end gap-2">
          <Button variant="outline" className="h-9" onClick={onClose} disabled={busy}>
            No, keep it
          </Button>
          <Button variant="destructive" className="h-9" onClick={remove} disabled={busy || Boolean(blocked)}>
            {busy && <Loader2 className="animate-spin" aria-hidden />}
            Yes, delete
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

/** Knappen Delete på klippkortet. Frågar först. Vid 409 säger rutan varför och visar posterna. */
export function DeleteClip({ clipId, onDeleted }: { clipId: number; onDeleted: (clipId: number) => void }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button className="h-9 justify-start" variant="ghost" onClick={() => setOpen(true)}>
        <Trash2 aria-hidden />
        Delete
      </Button>
      {open && (
        <DeleteClipDialog
          clipId={clipId}
          onClose={() => setOpen(false)}
          onDone={() => {
            setOpen(false);
            onDeleted(clipId);
          }}
        />
      )}
    </>
  );
}
