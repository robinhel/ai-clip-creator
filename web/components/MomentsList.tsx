"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Loader2, Play, Scissors } from "lucide-react";
import { Button } from "@/components/ui/button";
import { scoreTone } from "@/components/ClipResultRow";
import { api } from "@/lib/api";
import { stepOf } from "@/lib/steps";
import { clippable, type MomentSort, shownMoments, signalColor, signalLabel, signalsIn, span } from "@/lib/moments";
import { cn } from "@/lib/utils";
import type { Moment, RunMoments } from "@/lib/types";

const errorText = (err: unknown, fallback: string) => (err instanceof Error ? err.message : fallback);

const SUBSCORES = [
  ["hook", "Hook"],
  ["engagement", "Engagement"],
  ["value", "Value"],
  ["shareability", "Shareability"],
] as const;

const pressed = "px-3 py-1.5 whitespace-nowrap text-muted-foreground hover:text-foreground aria-pressed:bg-panel aria-pressed:text-foreground";

/** Andelen per signal som en stapel, med namn och procent under. */
function Signals({ signals }: { signals: Record<string, number> }) {
  const parts = Object.entries(signals)
    .filter(([, share]) => share > 0)
    .sort((a, b) => b[1] - a[1]);
  if (parts.length === 0) return null;
  return (
    <div className="mt-1.5">
      <div className="flex h-1.5 w-48 overflow-hidden rounded-full bg-line" aria-hidden>
        {parts.map(([s, share]) => (
          <span key={s} style={{ width: `${share * 100}%`, background: signalColor(s) }} />
        ))}
      </div>
      <p className="mt-1 text-xs text-muted-foreground">
        {parts.map(([s, share]) => `${signalLabel(s)} ${Math.round(share * 100)}%`).join(", ")}
      </p>
    </div>
  );
}

/** Kön visar klippet i fliken för dess status. Nekade ligger under Att granska, postade under Posted. */
const queueTab = (status: Moment["clip_status"]) => (status ? (stepOf(status) ?? (status === "nekad" ? "granska" : "postade")) : "granska");

/** Ögonblickets läge: avfärda, ångra, länk till klippet eller att det klipps. */
function RowAction({ moment, name, onStatus }: { moment: Moment; name: string; onStatus: (status: "ny" | "avfardad") => void }) {
  if (moment.status === "klippt" && moment.clip_id != null) {
    return (
      <Link href={`/queue?tab=${queueTab(moment.clip_status)}#klipp-${moment.clip_id}`} className="text-sm text-good underline-offset-4 hover:underline">
        Open the clip
      </Link>
    );
  }
  if (moment.status === "vald") return <span className="text-sm text-muted-foreground">Being clipped</span>;
  if (moment.status === "avfardad") {
    return (
      <Button variant="outline" size="sm" aria-label={`Undo dismiss of ${name}`} onClick={() => onStatus("ny")}>
        Undo
      </Button>
    );
  }
  return (
    <Button variant="outline" size="sm" aria-label={`Dismiss ${name}`} onClick={() => onStatus("avfardad")}>
      Dismiss
    </Button>
  );
}

function MomentRow({
  moment,
  checked,
  onCheck,
  onStatus,
  error,
}: {
  moment: Moment;
  checked: boolean;
  onCheck: (on: boolean) => void;
  onStatus: (status: "ny" | "avfardad") => void;
  error?: string;
}) {
  const [preview, setPreview] = useState(false);
  const title = moment.title || "Untitled moment";
  const name = moment.title || span(moment); // skärmläsarens namn på knapparna: rubriken, annars tiden
  return (
    <li className={cn("flex gap-3 border-b border-line py-3 last:border-b-0", moment.status === "avfardad" && "opacity-60")}>
      <input
        type="checkbox"
        aria-label={`Choose ${title}`}
        checked={checked}
        disabled={moment.status !== "ny"}
        onChange={(e) => onCheck(e.target.checked)}
        className="mt-1 size-4 accent-[#7c5cff]"
      />
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <span className={cn("text-lg font-semibold tabular-nums", scoreTone(moment.score))}>{Math.round(moment.score)}</span>
          <h3 className="font-medium" title={moment.reason || undefined}>
            {title}
          </h3>
          <span className="text-sm text-muted-foreground tabular-nums">{span(moment)}</span>
        </div>
        {moment.quote && <p className="mt-1 text-sm text-muted-foreground italic">“{moment.quote}”</p>}
        {moment.subscores && (
          <p className="mt-1 text-xs text-muted-foreground tabular-nums">
            {SUBSCORES.map(([key, label]) => `${label} ${moment.subscores?.[key]}`).join(" · ")}
          </p>
        )}
        <Signals signals={moment.signals} />
        {moment.problem && <p className="mt-1 text-sm text-warn">{moment.problem}</p>}
        {error && (
          <p role="alert" className="mt-1 text-sm text-bad">
            {error}
          </p>
        )}
        {preview &&
          (moment.has_video ? (
            <video
              src={`${api.campaign.materialVideoUrl(moment.vod_id)}#t=${moment.start_s},${moment.end_s}`}
              controls
              playsInline
              preload="none"
              aria-label={`Preview of ${title}`}
              className="mt-2 aspect-video w-full max-w-md rounded-xl bg-black"
            />
          ) : (
            <p className="mt-2 text-sm text-muted-foreground">The video file is gone, so there is no preview.</p>
          ))}
      </div>
      <div className="flex shrink-0 flex-col items-end gap-2">
        <Button variant="outline" size="sm" aria-label={`Preview ${name}`} aria-pressed={preview} onClick={() => setPreview((p) => !p)}>
          <Play aria-hidden />
          Preview
        </Button>
        <RowAction moment={moment} name={name} onStatus={onStatus} />
      </div>
    </li>
  );
}

/** Ögonblicken i en körning: välj de som ska klippas, avfärda resten. */
export function MomentsList({ runId }: { runId: number }) {
  const router = useRouter();
  const [data, setData] = useState<RunMoments | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sort, setSort] = useState<MomentSort>("time");
  const [signal, setSignal] = useState<string | null>(null);
  const [dismissed, setDismissed] = useState(false);
  const [checked, setChecked] = useState<Set<number>>(new Set());
  const [clipping, setClipping] = useState(false);
  const [clipError, setClipError] = useState<string | null>(null);
  const [rowErrors, setRowErrors] = useState<Record<number, string>>({});

  const load = useCallback(async () => {
    try {
      setData(await api.campaign.runs.moments(runId));
      setError(null);
    } catch (err) {
      setError(errorText(err, "Could not load the moments"));
    }
  }, [runId]);
  useEffect(() => {
    load();
  }, [load]);

  if (!data) {
    return (
      <p role={error ? "alert" : "status"} className={cn("text-sm", error ? "text-bad" : "text-muted-foreground")}>
        {error ?? "Loading the moments…"}
      </p>
    );
  }

  const moments = data.moments;
  const shown = shownMoments(moments, { sort, signal, dismissed });
  const dismissedCount = moments.filter((m) => m.status === "avfardad").length;
  const toClip = clippable(moments, checked);

  function check(id: number, on: boolean) {
    setChecked((prev) => {
      const next = new Set(prev);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });
  }

  async function setStatus(id: number, status: "ny" | "avfardad") {
    setRowErrors((all) => ({ ...all, [id]: "" }));
    try {
      const updated = await api.campaign.moments.update(id, status);
      setData((d) => d && { ...d, moments: d.moments.map((m) => (m.id === id ? updated : m)) });
      if (status === "avfardad") check(id, false);
    } catch (err) {
      setRowErrors((all) => ({ ...all, [id]: errorText(err, "Could not change the moment. Try again.") }));
    }
  }

  async function clipThese() {
    setClipping(true);
    setClipError(null);
    try {
      const { run_id } = await api.campaign.runs.clipMoments(runId, toClip);
      router.push(`/runs/${run_id}`);
    } catch (err) {
      setClipError(errorText(err, "Could not start the clipping. Try again."));
      setClipping(false);
    }
  }

  const signals = signalsIn(moments);

  return (
    <section>
      <div className="mb-3 flex flex-wrap items-center gap-3 text-[13px]">
        <span className="text-muted-foreground">Sort:</span>
        <div className="flex overflow-hidden rounded-[9px] border border-line">
          {(
            [
              ["time", "Time order"],
              ["score", "Score"],
            ] as const
          ).map(([id, label]) => (
            <button key={id} aria-pressed={sort === id} onClick={() => setSort(id)} className={pressed}>
              {label}
            </button>
          ))}
        </div>
        {signals.length > 0 && (
          <>
            <span className="text-muted-foreground">Signal:</span>
            <div className="flex max-w-full flex-wrap overflow-hidden rounded-[9px] border border-line">
              {[null, ...signals].map((s) => (
                <button key={s ?? "all"} aria-pressed={signal === s} onClick={() => setSignal(s)} className={pressed}>
                  {s == null ? "All" : signalLabel(s)}
                </button>
              ))}
            </div>
          </>
        )}
        {dismissedCount > 0 && (
          <button aria-pressed={dismissed} onClick={() => setDismissed((d) => !d)} className={cn(pressed, "rounded-[9px] border border-line")}>
            Show dismissed ({dismissedCount})
          </button>
        )}
        <span className="flex-1" />
        <Button onClick={clipThese} disabled={toClip.length === 0 || clipping}>
          {clipping ? <Loader2 className="animate-spin" aria-hidden /> : <Scissors aria-hidden />}
          Clip these ({toClip.length})
        </Button>
      </div>
      {clipError && (
        <p role="alert" className="mb-3 text-sm text-bad">
          {clipError}
        </p>
      )}
      {shown.length === 0 ? (
        <p className="rounded-2xl border border-dashed border-line px-4 py-8 text-center text-sm text-muted-foreground">
          {moments.length === 0 ? "Claude found no moments in this project." : "No moments match the filter."}
        </p>
      ) : (
        <ul className="rounded-2xl border border-line px-4">
          {shown.map((m) => (
            <MomentRow
              key={m.id}
              moment={m}
              checked={checked.has(m.id)}
              onCheck={(on) => check(m.id, on)}
              onStatus={(status) => setStatus(m.id, status)}
              error={rowErrors[m.id] || undefined}
            />
          ))}
        </ul>
      )}
    </section>
  );
}
