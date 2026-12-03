"use client";

import { useState } from "react";
import { ChevronDown, Loader2, Trash2 } from "lucide-react";
import { ErrorLine } from "@/components/CampaignArchive";
import { diskSize } from "@/components/DeleteVod";
import { Button } from "@/components/ui/button";
import {
  cleanupApi,
  errorText,
  type CleanupCampaign,
  type CleanupOverview,
  type CleanupVod,
  type CleanupVodsResult,
} from "@/lib/cleanupApi";
import { campaignLabel, hasCampaign } from "@/lib/campaignName";

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

/** Ja och Nej under listan över det som tas bort. */
function ConfirmRow({ label, busy, onYes, onNo }: { label: string; busy: boolean; onYes: () => void; onNo: () => void }) {
  return (
    <div className="flex flex-wrap gap-2">
      <Button variant="destructive" className="h-8 text-[13px]" onClick={onYes} disabled={busy}>
        {busy && <Loader2 className="animate-spin" aria-hidden />}
        {label}
      </Button>
      <Button variant="outline" className="h-8 text-[13px]" onClick={onNo} disabled={busy}>
        No, keep them
      </Button>
    </div>
  );
}

function Done({ text }: { text: string }) {
  return (
    <p role="status" className="text-sm text-good">
      {text}
    </p>
  );
}

/** Varför VOD-filen inte tas bort, eller inget. */
function vodNote(v: CleanupVod): string | null {
  if (v.in_use) return "kept: a run uses it now";
  if (v.other_campaigns.length) return `kept: also used by ${v.other_campaigns.join(", ")}`;
  if (v.top_clips.length) return `has top clips (${v.top_clips.map((c) => `${c.title}, ${c.views} views`).join("; ")}): kept unless you tick the box`;
  return null;
}

function vodsResultText(r: CleanupVodsResult): string {
  const skipped = r.skipped.length ? ` ${plural(r.skipped.length, "file")} kept: ${r.skipped.map((s) => `${s.vod_id} (${s.reason})`).join(", ")}.` : "";
  return `${plural(r.removed.length, "VOD file")} deleted, ${diskSize(r.freed_bytes)} freed.${skipped}`;
}

/** VOD-filer som sparades för att de har toppklipp, och "Delete them too (force)", som frågar en gång till. */
function ForceAgain({ result, busy, ask, onAsk, onYes }: {
  result: CleanupVodsResult;
  busy: boolean;
  ask: boolean;
  onAsk: (ask: boolean) => void;
  onYes: () => void;
}) {
  return (
    <div className="space-y-2 text-sm text-warn">
      <p>
        ⚠️ Kept because they have top clips:{" "}
        {result.warnings.map((w) => `${w.vod_id} (${diskSize(w.bytes)}, ${plural(w.clips.length, "clip")})`).join(", ")}.
      </p>
      {ask ? (
        <div className="space-y-2 rounded-lg border border-line p-3 text-foreground">
          <p>These VOD files are deleted, even though they have top clips. The clips keep their own files.</p>
          <ConfirmRow label="Yes, delete them too" busy={busy} onYes={onYes} onNo={() => onAsk(false)} />
        </div>
      ) : (
        <Button variant="destructive" className="h-8 text-[13px]" disabled={busy} onClick={() => onAsk(true)}>
          Delete them too (force)
        </Button>
      )}
    </div>
  );
}

/** En kampanj: disken, VOD-filerna och knappen Delete VOD files. */
function CampaignDisk({ c, onChanged }: { c: CleanupCampaign; onChanged: () => void }) {
  const [open, setOpen] = useState(false);
  const [force, setForce] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<CleanupVodsResult | null>(null);
  // "Delete them too (force)" frågar en gång till innan filerna med toppklipp tas bort.
  const [askForce, setAskForce] = useState(false);

  async function run(withForce: boolean) {
    setBusy(true);
    setError(null);
    try {
      setResult(await cleanupApi.vods(c.profile, withForce));
      setOpen(false);
      setAskForce(false);
      onChanged();
    } catch (err) {
      setError(errorText(err, "Could not delete the VOD files"));
    } finally {
      setBusy(false);
    }
  }

  const vodBytes = c.vods.reduce((sum, v) => sum + v.bytes, 0);
  return (
    <li data-campaign={c.profile} className="space-y-2 border-t border-line py-3 first:border-t-0">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <p className="font-medium">
            {hasCampaign(c.profile) ? c.campaign || c.profile : campaignLabel(c.profile)}
            {!c.exists && <span className="text-muted-foreground"> (deleted)</span>}
            {c.archived && <span className="text-muted-foreground"> (archived)</span>}
          </p>
          <p className="text-[13px] text-muted-foreground tabular-nums">
            work {diskSize(c.work_bytes)}, out {diskSize(c.out_bytes)}, {plural(c.vods.length, "VOD file")} {diskSize(vodBytes)}
          </p>
        </div>
        {vodBytes > 0 && !open && (
          <Button variant="outline" className="h-8 text-[13px]" onClick={() => setOpen(true)}>
            <Trash2 aria-hidden />
            Delete VOD files
          </Button>
        )}
      </div>
      {open && (
        <div className="space-y-2 rounded-lg border border-line p-3 text-sm">
          <p>These VOD files are deleted. The clips keep their own files.</p>
          <ul className="list-disc space-y-1 pl-5 text-muted-foreground">
            {c.vods.map((v) => {
              const note = vodNote(v);
              return (
                <li key={v.vod_id}>
                  {v.vod_id}, {diskSize(v.bytes)}
                  {note && <span className="text-warn">, {note}</span>}
                </li>
              );
            })}
          </ul>
          {c.vods.some((v) => v.top_clips.length) && (
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={force} onChange={(e) => setForce(e.target.checked)} disabled={busy} />
              Also delete VOD files with top clips (force)
            </label>
          )}
          <ConfirmRow label="Yes, delete the VOD files" busy={busy} onYes={() => run(force)} onNo={() => setOpen(false)} />
        </div>
      )}
      <ErrorLine text={error} />
      {result && <Done text={vodsResultText(result)} />}
      {result && result.warnings.length > 0 && (
        <ForceAgain result={result} busy={busy} ask={askForce} onAsk={setAskForce} onYes={() => run(true)} />
      )}
    </li>
  );
}

function BackupsPart({ overview, onChanged }: { overview: CleanupOverview; onChanged: () => void }) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const remove = overview.backups.flatMap((b) => b.remove);

  async function run() {
    setBusy(true);
    setError(null);
    try {
      const r = await cleanupApi.backups(false);
      setDone(`${plural(r.removed.length, "backup file")} deleted, ${diskSize(r.freed_bytes)} freed.`);
      setOpen(false);
      onChanged();
    } catch (err) {
      setError(errorText(err, "Could not delete the backup files"));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-2">
      <h3 className="font-medium">Backup files</h3>
      <p className="text-sm text-muted-foreground">The three newest backups of each file are kept.</p>
      {overview.backups.length === 0 && <p className="text-sm text-muted-foreground">No backup files.</p>}
      {overview.backups.length > 0 && (
        <ul className="space-y-1 text-sm">
          {overview.backups.map((b) => (
            <li key={b.file}>
              <span className="font-mono">{b.file}</span>: {b.keep.length} kept, {b.remove.length} to delete
            </li>
          ))}
        </ul>
      )}
      {remove.length > 0 && !open && (
        <Button variant="outline" className="h-8 text-[13px]" onClick={() => setOpen(true)}>
          <Trash2 aria-hidden />
          Delete {plural(remove.length, "old backup file")}, {diskSize(overview.backups_remove_bytes)}
        </Button>
      )}
      {open && (
        <div className="space-y-2 rounded-lg border border-line p-3 text-sm">
          <p>These files are deleted:</p>
          <ul className="max-h-48 list-disc space-y-0.5 overflow-y-auto pl-5 font-mono text-[13px] text-muted-foreground">
            {remove.map((f) => (
              <li key={f.path}>
                {f.path}, {diskSize(f.bytes)}
              </li>
            ))}
          </ul>
          <ConfirmRow label="Yes, delete them" busy={busy} onYes={run} onNo={() => setOpen(false)} />
        </div>
      )}
      <ErrorLine text={error} />
      {done && <Done text={done} />}
    </div>
  );
}

/** Gamla schemalagda poster eller dolda scout-förslag: dry_run visar listan, sedan tas de bort. */
function DryRunPart({ title, about, count, what, call, onChanged }: {
  title: string;
  about: string;
  count: number;
  what: string;
  call: (dryRun: boolean) => Promise<{ removed: number; items: (string | number)[] }>;
  onChanged: () => void;
}) {
  const [items, setItems] = useState<(string | number)[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  async function step(dryRun: boolean) {
    setBusy(true);
    setError(null);
    try {
      const r = await call(dryRun);
      if (dryRun) {
        setItems(r.items);
      } else {
        setItems(null);
        setDone(`${plural(r.removed, what)} deleted.`);
        onChanged();
      }
    } catch (err) {
      setError(errorText(err, `Could not delete the ${what}s`));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-2">
      <h3 className="font-medium">{title}</h3>
      <p className="text-sm text-muted-foreground">
        {about} Now: {count}.
      </p>
      {count > 0 && items === null && (
        <Button variant="outline" className="h-8 text-[13px]" onClick={() => step(true)} disabled={busy}>
          {busy && <Loader2 className="animate-spin" aria-hidden />}
          Show what is deleted
        </Button>
      )}
      {items !== null && (
        <div className="space-y-2 rounded-lg border border-line p-3 text-sm">
          {items.length === 0 ? (
            <p>Nothing to delete.</p>
          ) : (
            <>
              <p>These {plural(items.length, what)} are deleted:</p>
              <p className="max-h-32 overflow-y-auto font-mono text-[13px] break-words text-muted-foreground">{items.join(", ")}</p>
            </>
          )}
          <ConfirmRow label="Yes, delete them" busy={busy} onYes={() => step(false)} onNo={() => setItems(null)} />
        </div>
      )}
      <ErrorLine text={error} />
      {done && <Done text={done} />}
    </div>
  );
}

/** Delen Städa i Settings: disk per kampanj, VOD-filer, backupfiler, gamla schemalagda poster och dolda scout-förslag. */
export function CleanupClient() {
  const [overview, setOverview] = useState<CleanupOverview | null>(null);
  const [error, setError] = useState<string | null>(null);

  function load() {
    setError(null);
    cleanupApi
      .overview()
      .then(setOverview)
      .catch((err) => setError(errorText(err, "Could not load the disk use")));
  }

  // Disken räknas först när delen öppnas, inte vid varje besök på Settings: det tar tid på servern.
  return (
    <details
      id="stada"
      onToggle={(e) => e.currentTarget.open && !overview && load()}
      className="group mt-4 scroll-mt-24 rounded-2xl border border-line bg-panel space-y-5 p-5"
    >
      <summary className="cursor-pointer list-none rounded-md focus-visible:outline-2 focus-visible:outline-brand [&::-webkit-details-marker]:hidden">
        <h2 className="flex items-center gap-2 text-lg font-semibold">
          <ChevronDown className="size-4 transition-transform group-open:rotate-180" aria-hidden />
          Clean up
        </h2>
        <span className="mt-1 block text-sm text-muted-foreground">
          Free disk space and remove old things. Every button shows what is deleted first.
        </span>
      </summary>
      <ErrorLine text={error} />
      {!overview && !error && <p className="text-sm text-muted-foreground">Loading the disk use…</p>}
      {overview && (
        <>
          <div className="space-y-1">
            <h3 className="font-medium">Disk per campaign</h3>
            {overview.campaigns.length === 0 ? (
              <p className="text-sm text-muted-foreground">No campaigns use disk space.</p>
            ) : (
              <ul>
                {overview.campaigns.map((c) => (
                  <CampaignDisk key={c.profile} c={c} onChanged={load} />
                ))}
              </ul>
            )}
          </div>
          <BackupsPart overview={overview} onChanged={load} />
          <DryRunPart
            title="Old scheduled posts"
            about="Scheduled posts that are done or cancelled, older than 30 days."
            count={overview.scheduled_old}
            what="scheduled post"
            call={async (dryRun) => {
              const r = await cleanupApi.scheduled(dryRun);
              return { removed: r.removed, items: r.ids };
            }}
            onChanged={load}
          />
          <DryRunPart
            title="Hidden scout suggestions"
            about="Suggestions under New campaigns that you hid more than 30 days ago."
            count={overview.scout_hidden}
            what="scout suggestion"
            call={async (dryRun) => {
              const r = await cleanupApi.scout(dryRun);
              return { removed: r.removed, items: r.refs };
            }}
            onChanged={load}
          />
        </>
      )}
    </details>
  );
}
