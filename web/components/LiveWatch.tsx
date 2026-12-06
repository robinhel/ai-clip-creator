"use client";

import { useState } from "react";
import Link from "next/link";
import { AlertTriangle, Radio } from "lucide-react";
import { Button } from "@/components/ui/button";
import { errorMessage, modeText, newestFirst, peakHref, statusText, timeText } from "@/lib/live";
import { liveApi, type LiveMode, type Peak, type PeakStatus } from "@/lib/liveApi";
import { useLiveWatches } from "@/lib/useLiveWatches";

const STATUS_TONE: Partial<Record<PeakStatus, string>> = { klar: "text-good", fel: "text-bad" };

/** Bevaka live: medan kanalen är live gör appen klipp när chatten exploderar. Visas bara för kampanjer med en kanal. */
export function LiveWatch({ profile }: { profile: string }) {
  const { watches, setWatches, error, setError } = useLiveWatches(profile);
  const [busy, setBusy] = useState(false);

  if (watches === undefined) return error ? <LoadError error={error} /> : null;
  const watch = watches[0];
  // Utan kanal finns kampanjen inte i listan, och då visas inget.
  if (!watch) return null;
  const watching = watch.watching;

  function save(next: boolean, mode?: LiveMode) {
    setBusy(true);
    setError(null);
    liveApi
      .setWatching(profile, next, mode)
      .then((next) => setWatches([next]))
      .catch((err) => setError(errorMessage(err, "That did not work. Try again.")))
      .finally(() => setBusy(false));
  }

  return (
    <section aria-label="Live clips" className="mt-4 max-w-[760px] rounded-2xl border border-line bg-panel p-5">
      <Header channel={watch.channel} watching={watching} busy={busy} onToggle={() => save(!watching)} />
      <ModeChoice mode={watch.mode} busy={busy} onChange={(mode) => save(watching, mode)} />
      <WatchStatus watching={watching} live={watch.live} />
      <Problems warning={watch.error} error={error} />
      {(watching || watch.peaks.length > 0) && <Peaks peaks={watch.peaks} />}
    </section>
  );
}

/** Den första läsningen gick inte. Kortet visar felet, och sidan läser om tills det går. */
function LoadError({ error }: { error: string }) {
  return (
    <section aria-label="Live clips" className="mt-4 max-w-[760px] rounded-2xl border border-line bg-panel p-5">
      <h2 className="font-semibold">Live clips</h2>
      <Problems warning={null} error={error} />
    </section>
  );
}

function Header({ channel, watching, busy, onToggle }: { channel: string; watching: boolean; busy: boolean; onToggle: () => void }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div className="min-w-0">
        <h2 className="font-semibold">Live clips</h2>
        <p className="text-sm text-muted-foreground">
          Watches the chat on twitch.tv/{channel} and reacts when it explodes.
        </p>
      </div>
      <Button variant={watching ? "outline" : "default"} onClick={onToggle} disabled={busy}>
        <Radio aria-hidden />
        {watching ? "Stop watching" : "Watch live"}
      </Button>
    </div>
  );
}

const MODES: [LiveMode, string][] = [
  ["klipp", "Make clips"],
  ["ogonblick", "Show moments"],
];

/** Make clips eller Show moments för varje topp. Används också för en fri kanal. */
export function ModeChoice({ mode, busy, onChange }: { mode: LiveMode; busy: boolean; onChange: (mode: LiveMode) => void }) {
  return (
    <div role="radiogroup" aria-label="What a peak makes" className="mt-3 flex flex-wrap gap-2">
      {MODES.map(([value, label]) => (
        <Button
          key={value}
          role="radio"
          aria-checked={mode === value}
          variant={mode === value ? "default" : "outline"}
          size="sm"
          disabled={busy}
          onClick={() => mode !== value && onChange(value)}
        >
          {label}
        </Button>
      ))}
      <p className="w-full text-sm text-muted-foreground">{modeText(mode)}</p>
    </div>
  );
}

/** warning: bevakningens eget fel från servern. error: anropet från sidan gick inte. Används också på Hem. */
export function Problems({ warning, error }: { warning: string | null; error: string | null }) {
  return (
    <>
      {warning && (
        <p role="status" className="mt-3 flex gap-2 rounded-lg border border-[#5a4416] bg-[#1b160b] px-3 py-2 text-sm text-warn">
          <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden />
          <span>{warning}</span>
        </p>
      )}
      {error && (
        <p role="alert" className="mt-3 text-sm text-bad">
          {error}
        </p>
      )}
    </>
  );
}

function WatchStatus({ watching, live }: { watching: boolean; live: boolean }) {
  if (!watching) return null;
  if (!live) return <p className="mt-3 text-sm text-muted-foreground">Waiting for the channel to go live</p>;
  return (
    <p className="mt-3">
      <span className="rounded-md bg-bad px-2 py-0.5 text-xs font-semibold text-white">Live now</span>
    </p>
  );
}

/** Topparna i chatten, senaste först, med länk till körningen. Används också på Hem. */
export function Peaks({ peaks }: { peaks: Peak[] }) {
  if (peaks.length === 0) return <p className="mt-4 text-sm text-muted-foreground">No peaks yet.</p>;
  return (
    <ul aria-label="Peaks in the chat" className="mt-4 rounded-2xl border border-line px-3">
      {newestFirst(peaks).map((p) => (
        <PeakRow key={p.n} peak={p} />
      ))}
    </ul>
  );
}

function PeakRow({ peak }: { peak: Peak }) {
  const href = peakHref(peak);
  return (
    <li className="flex flex-wrap items-baseline gap-x-3 gap-y-1 border-b border-line py-3 text-sm last:border-b-0">
      <span className="text-muted-foreground tabular-nums">{timeText(peak.at)}</span>
      <span className="font-medium">Peak {peak.n}</span>
      <span className={STATUS_TONE[peak.status] ?? "text-muted-foreground"}>{statusText(peak.status)}</span>
      {href && (
        <Link href={href} className="ml-auto font-medium text-foreground underline underline-offset-4 hover:text-brand">
          {peak.mode === "ogonblick" ? "Show the moments" : "Open the run"}
        </Link>
      )}
      {peak.reason && <p className="basis-full text-muted-foreground">{peak.reason}</p>}
    </li>
  );
}
