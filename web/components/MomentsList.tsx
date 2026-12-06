"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Loader2, Play, Plus, Search } from "lucide-react";
import { Button } from "@/components/ui/button";
import { scoreTone } from "@/components/ClipResultRow";
import { AddMoment } from "@/components/AddMoment";
import { BulkBar } from "@/components/BulkBar";
import { api, listTemplates } from "@/lib/api";
import { DEMO } from "@/lib/demo";
import { pollWhileVisible } from "@/lib/poll";
import type { EditTemplate } from "@/lib/recipe";
import { stepOf } from "@/lib/steps";
import { scoreTitle, shownSubscores } from "@/lib/subscores";
import { NO_CAMPAIGN } from "@/lib/campaignName";
import {
  clippable,
  hitsFirst,
  mergeHits,
  type MomentSort,
  momentsIntro,
  queryProblem,
  shownMoments,
  signalColor,
  signalLabel,
  signalsIn,
  span,
} from "@/lib/moments";
import { cn } from "@/lib/utils";
import type { Moment, MomentSearch, RunMoments } from "@/lib/types";

const errorText = (err: unknown, fallback: string) => (err instanceof Error ? err.message : fallback);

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
  const inEditor = moment.clip_status === "redigeras" && !DEMO;
  if (inEditor && moment.clip_id != null) {
    return (
      <Link href={`/edit/${moment.clip_id}`} className="text-sm text-good underline-offset-4 hover:underline">
        Open in editor
      </Link>
    );
  }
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
  hit,
  checked,
  onCheck,
  onStatus,
  error,
  readOnly,
}: {
  moment: Moment;
  /** Träff i den senaste sökningen. */
  hit: boolean;
  checked: boolean;
  onCheck: (on: boolean) => void;
  onStatus: (status: "ny" | "avfardad") => void;
  error?: string;
  /** Körningen pågår: ingen kryssruta och inga åtgärder, bara Preview. */
  readOnly: boolean;
}) {
  const [preview, setPreview] = useState(false);
  const title = moment.title || "Untitled moment";
  const name = moment.title || span(moment); // skärmläsarens namn på knapparna: rubriken, annars tiden
  return (
    <li className={cn("flex gap-3 border-b border-line py-3 last:border-b-0", moment.status === "avfardad" && "opacity-60")}>
      {!readOnly && (
        <input
          type="checkbox"
          aria-label={`Choose ${title}`}
          checked={checked}
          disabled={moment.status !== "ny"}
          onChange={(e) => onCheck(e.target.checked)}
          className="mt-1 size-4 accent-[#7c5cff]"
        />
      )}
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
          <span className={cn("text-lg font-semibold tabular-nums", scoreTone(moment.score))}>{moment.source === "manuell" ? "–" : Math.round(moment.score)}</span>
          <h3 className="font-medium" title={moment.reason || undefined}>
            {title}
          </h3>
          <span className="text-sm text-muted-foreground tabular-nums">{span(moment)}</span>
          {(hit || moment.source === "sok") && (
            <span className="rounded-full bg-brand/15 px-2 py-0.5 text-xs font-medium text-brand">Search</span>
          )}
        </div>
        {moment.quote && <p className="mt-1 text-sm text-muted-foreground italic">“{moment.quote}”</p>}
        {moment.subscores && (
          <p className="mt-1 text-xs text-muted-foreground tabular-nums" title={scoreTitle(moment.subscores)}>
            {shownSubscores(moment.subscores)
              .map(({ label, points, hint }) => `${label} ${points}${hint ? ` (${hint})` : ""}`)
              .join(" · ")}
          </p>
        )}
        {(moment.why ?? []).length > 0 && <p className="mt-1 text-xs text-muted-foreground">Why: {moment.why?.join(" · ")}</p>}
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
        {!readOnly && <RowAction moment={moment} name={name} onStatus={onStatus} />}
      </div>
    </li>
  );
}

/** Ögonblicken i en körning: välj de som ska klippas, avfärda resten. */
export function MomentsList({ runId }: { runId: number }) {
  const [data, setData] = useState<RunMoments | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sort, setSort] = useState<MomentSort>("time");
  const [signal, setSignal] = useState<string | null>(null);
  const [dismissed, setDismissed] = useState(false);
  const [checked, setChecked] = useState<Set<number>>(new Set());
  const [rowErrors, setRowErrors] = useState<Record<number, string>>({});
  const [hitIds, setHitIds] = useState<number[]>([]);
  const [adding, setAdding] = useState(false);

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

  // Medan körningen pågår fylls listan på: läs om var 3:e sekund. När den är klar, en sista läsning.
  const running = data?.running ?? false;
  const wasRunning = useRef(false);
  useEffect(() => {
    if (running) {
      wasRunning.current = true;
      return pollWhileVisible(load, 3_000);
    }
    if (wasRunning.current) {
      wasRunning.current = false;
      void load();
    }
  }, [running, load]);

  if (!data) {
    return (
      <p role={error ? "alert" : "status"} className={cn("text-sm", error ? "text-bad" : "text-muted-foreground")}>
        {error ?? "Loading the moments…"}
      </p>
    );
  }

  const moments = data.moments;
  const shown = hitsFirst(shownMoments(moments, { sort, signal, dismissed }), hitIds);
  const dismissedCount = moments.filter((m) => m.status === "avfardad").length;
  const selectable = shown.filter((m) => m.status === "ny").map((m) => m.id);
  // Bara de valda som syns och går att klippa, så att antalet stämmer med raderna.
  const toClip = clippable(shown, checked);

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

  const signals = signalsIn(moments);

  function found(result: MomentSearch) {
    setData((d) => d && { ...d, moments: mergeHits(d.moments, result.moments) });
    setHitIds(result.moments.map((m) => m.id));
  }

  return (
    <section>
      <p className="mb-5 text-sm text-muted-foreground">{momentsIntro(data.mode)}</p>
      {running ? (
        <p role="status" className="mb-4 flex items-center gap-2 rounded-xl border border-line bg-panel px-3 py-2 text-sm">
          <Loader2 className="size-4 animate-spin" aria-hidden />
          Claude is still choosing. New moments show up here.
        </p>
      ) : (
        <MomentSearchBox runId={runId} profile={data.profile} game={data.game} onFound={found} onClear={() => setHitIds([])} />
      )}
      {adding && (
        <AddMoment
          runId={runId}
          vodId={data.vod_id}
          hasVideo={moments[0]?.has_video ?? true}
          onClose={() => setAdding(false)}
          onAdded={(m) => {
            setData((d) => d && { ...d, moments: [...d.moments, m] });
            setAdding(false);
          }}
        />
      )}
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
        {!running && !adding && !DEMO && (
          <Button variant="outline" onClick={() => setAdding(true)}>
            <Plus aria-hidden />
            Add moment
          </Button>
        )}
      </div>
      {!running && (
        <MomentsBulk
          runId={runId}
          toClip={toClip}
          selectable={selectable}
          titleOf={(id) => moments.find((m) => m.id === id)?.title || "Untitled moment"}
          onSelect={(ids) => setChecked(new Set(ids))}
        />
      )}
      {/* Under körningen säger statusraden ovan att Claude fortfarande väljer. */}
      {shown.length === 0 && running && moments.length === 0 ? null : shown.length === 0 ? (
        <p className="mt-3 rounded-2xl border border-dashed border-line px-4 py-8 text-center text-sm text-muted-foreground">
          {moments.length === 0 ? "Claude found no moments in this project." : "No moments match the filter."}
        </p>
      ) : (
        <ul className="mt-3 rounded-2xl border border-line px-4">
          {shown.map((m) => (
            <MomentRow
              key={m.id}
              moment={m}
              hit={hitIds.includes(m.id)}
              checked={checked.has(m.id)}
              onCheck={(on) => check(m.id, on)}
              onStatus={(status) => setStatus(m.id, status)}
              error={rowErrors[m.id] || undefined}
              readOnly={running}
            />
          ))}
        </ul>
      )}
    </section>
  );
}

/** Raden för valda ögonblick: Clip these, Open in editor och Open in editor with template. */
function MomentsBulk({
  runId,
  toClip,
  selectable,
  titleOf,
  onSelect,
}: {
  runId: number;
  /** De valda som går att klippa. */
  toClip: number[];
  /** Raderna som Select all väljer: de som syns och har status ny. */
  selectable: number[];
  titleOf: (id: number) => string;
  onSelect: (ids: number[]) => void;
}) {
  const router = useRouter();
  const [clipping, setClipping] = useState(false);
  const [clipError, setClipError] = useState<string | null>(null);
  /** Mallarna för "Open in editor with template". null: listan är stängd. */
  const [templates, setTemplates] = useState<EditTemplate[] | null>(null);

  async function clipThese(opts: { edit?: boolean; templateId?: string | null } = {}) {
    setClipping(true);
    setClipError(null);
    try {
      const { run_id } = await api.campaign.runs.clipMoments(runId, toClip, opts);
      router.push(`/runs/${run_id}`);
    } catch (err) {
      setClipError(errorText(err, "Could not start the clipping. Try again."));
      setClipping(false);
    }
  }

  async function pickTemplate() {
    if (templates) return setTemplates(null);
    setClipError(null);
    try {
      setTemplates(await listTemplates());
    } catch (err) {
      setClipError(errorText(err, "Could not load the templates. Try again."));
    }
  }

  const actions = [
    { label: "Clip these", variant: "default" as const, run: () => void clipThese() },
    ...(DEMO
      ? []
      : [
          { label: "Open in editor", run: () => void clipThese({ edit: true }) },
          { label: "Open in editor with template", run: () => void pickTemplate() },
        ]),
  ];

  return (
    <>
      <BulkBar
        selected={toClip.length}
        total={selectable.length}
        actions={actions}
        busy={clipping}
        result={null}
        titleOf={titleOf}
        onSelectAll={() => onSelect(selectable)}
        onClear={() => onSelect([])}
        onCloseResult={() => {}}
      />
      {templates && (
        <div className="mt-2 flex flex-wrap items-center gap-1.5 text-sm" aria-label="Templates">
          <span className="text-muted-foreground">Template:</span>
          {templates.length === 0 && <span className="text-muted-foreground">No templates yet. Save one in the editor.</span>}
          {templates.map((t) => (
            <Button
              key={t.id}
              size="sm"
              variant="outline"
              disabled={clipping || toClip.length === 0}
              onClick={() => void clipThese({ edit: true, templateId: String(t.id) })}
            >
              {t.name}
            </Button>
          ))}
        </div>
      )}
      {clipError && (
        <p role="alert" className="mt-2 text-sm text-bad">
          {clipError}
        </p>
      )}
    </>
  );
}

/** Sökfältet överst i listan. Förslagen visas när fältet får fokus. 0 träffar visar andra frågor att prova. */
function MomentSearchBox({
  runId,
  profile,
  game,
  onFound,
  onClear,
}: {
  runId: number;
  profile: string | null;
  game: string | null;
  onFound: (result: MomentSearch) => void;
  onClear: () => void;
}) {
  const [query, setQuery] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<MomentSearch | null>(null);
  const [ideas, setIdeas] = useState<string[] | null>(null);
  const [focused, setFocused] = useState(false);

  /** Förslagen hämtas första gången fältet får fokus. */
  async function loadIdeas() {
    if (ideas) return;
    setIdeas([]);
    try {
      if (profile && profile !== NO_CAMPAIGN) setIdeas((await api.campaign.profile.searchIdeas(profile, game)).ideas);
    } catch {
      // Utan förslag går det ändå att söka.
    }
  }

  async function search(q: string) {
    if (busy) return;
    setQuery(q);
    const problem = queryProblem(q);
    if (problem) return setError(problem);
    setBusy(true);
    setError(null);
    try {
      const r = await api.campaign.runs.searchMoments(runId, q.trim());
      setResult(r);
      onFound(r);
    } catch (err) {
      setError(errorText(err, "Could not search. Try again."));
    } finally {
      setBusy(false);
    }
  }

  const chip = "rounded-full border border-line px-2.5 py-1 text-xs text-muted-foreground hover:text-foreground";
  return (
    <div className="mb-4">
      <form
        role="search"
        className="flex gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          void search(query);
        }}
      >
        <input
          aria-label="Search in the stream"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onFocus={() => {
            setFocused(true);
            void loadIdeas();
          }}
          onBlur={() => setFocused(false)}
          placeholder="Search in the stream, for example: rage, clutch, when he laughs"
          className="h-9 min-w-0 flex-1 rounded-lg border border-line bg-panel px-3 text-sm outline-none placeholder:text-muted-foreground focus:border-brand"
        />
        <Button type="submit" variant="outline" disabled={busy || !query.trim()}>
          {busy ? <Loader2 className="animate-spin" aria-hidden /> : <Search aria-hidden />}
          Search
        </Button>
        {result && (
          <Button
            type="button"
            variant="ghost"
            onClick={() => {
              setResult(null);
              onClear();
            }}
          >
            Clear
          </Button>
        )}
      </form>
      {focused && !result && ideas && ideas.length > 0 && (
        <div className="mt-2 flex flex-wrap gap-1.5" aria-label="Search ideas">
          {ideas.map((idea) => (
            // onMouseDown: klicket hinner före blur, som annars döljer förslagen.
            <button key={idea} type="button" disabled={busy} onMouseDown={(e) => e.preventDefault()} onClick={() => void search(idea)} className={chip}>
              {idea}
            </button>
          ))}
        </div>
      )}
      {error && (
        <p role="alert" className="mt-2 text-sm text-bad">
          {error}
        </p>
      )}
      {result && (
        <p role="status" className="mt-2 text-sm text-muted-foreground">
          {result.moments.length === 0
            ? `No moments match "${result.query}".`
            : `${result.moments.length} ${result.moments.length === 1 ? "hit" : "hits"} for "${result.query}", ${result.added} new.`}
          {!result.ranked && result.moments.length > 0 && " Sorted by the text search, without Claude."}
        </p>
      )}
      {result && result.moments.length === 0 && result.alternatives.length > 0 && (
        <div className="mt-2 flex flex-wrap items-center gap-1.5">
          <span className="text-sm text-muted-foreground">Try instead:</span>
          {result.alternatives.map((alt) => (
            <button key={alt} type="button" disabled={busy} onClick={() => void search(alt)} className={chip}>
              {alt}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
