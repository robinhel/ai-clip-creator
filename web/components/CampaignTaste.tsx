"use client";

import { useEffect, useState, type ReactNode } from "react";
import Link from "next/link";
import { BarChart3, ExternalLink, Loader2, RotateCw, Sparkles, Undo2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { api } from "@/lib/api";
import { PLATFORM_LABEL } from "@/components/CampaignStatusBadge";
import { OtherWinners } from "@/components/OtherWinners";
import type { CampaignLearning, CampaignTaste as TasteData, EfterliknaJob, FormatChoice, ProfileChange, ProfileChanges, Taste, TasteExample, ViralClip } from "@/lib/types";

const num = new Intl.NumberFormat("en-US");
const SOURCES: Record<ViralClip["source"], string> = {
  twitch: "Twitch",
  content_rewards: "Content Rewards",
  link: "Own link",
};
type Busy = "collect" | "link" | "analyse" | "efterlikna" | "recreate" | null;
/** GET /taste ger recreated: true på ett toppklipp som redan har ett eget klipp (anteckningen Förebild:). */
type Outlier = ViralClip & { recreated?: boolean };
const VOD_ID = /^[A-Za-z0-9_-]{1,80}$/; // mappens namn i work/, som servern kräver
const MOST_CLIPS = 20;

const clock = (s: number) => `${Math.floor(s / 3600)}:${String(Math.floor((s % 3600) / 60)).padStart(2, "0")}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
/** Visningarna i fältet: undefined när fältet är tomt, null när det inte är ett heltal 0 eller mer. */
function parseViews(text: string): number | null | undefined {
  if (text.trim() === "") return undefined;
  const n = Number(text);
  return Number.isInteger(n) && n >= 0 ? n : null;
}
/** Antalet klipp i fältet: ett heltal från 1 till 20, annars null. */
function parseMax(text: string): number | null {
  const n = Number(text);
  return text.trim() !== "" && Number.isInteger(n) && n >= 1 && n <= MOST_CLIPS ? n : null;
}
/** Hur många klipp som blev klara och hur många moment som inte gick att skära. */
function numbersText(job: EfterliknaJob): string {
  const clips = job.made === 1 ? "clip" : "clips";
  const moments = job.uncut === 1 ? "moment" : "moments";
  return `${job.made} ${clips} made, ${job.uncut} ${moments} could not be cut.`;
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

const POLL_MS = 5000;
const CHANGES_POLL_MS = 60_000;
const message = (err: unknown) => (err instanceof Error ? err.message : "Something went wrong. Try again.");

/** Smaken och klippen från servern. retry laddar om efter ett fel. */
function useTaste(id: string) {
  const [data, setData] = useState<TasteData | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let alive = true;
    setLoadError(null);
    setData(null);
    api.campaign.profile
      .taste(id)
      .then((d) => alive && setData(d))
      .catch((err) => alive && setLoadError(message(err)));
    return () => {
      alive = false;
    };
  }, [id, attempt]);

  // Ett bakgrundsjobb (länk eller analys) körs: läs smaken var 5:e sekund tills det är klart.
  const running = data?.running ?? false;
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => {
      api.campaign.profile
        .taste(id)
        .then(setData)
        .catch(() => undefined); // nästa varv försöker igen
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [id, running]);

  return { data, setData, loadError, retry: () => setAttempt((n) => n + 1) };
}

/** Det appen har lärt sig och hur det går. tasteUpdated är null tills smaken har laddats, så att /learning hämtas
 * en gång vid laddning. Laddas om när smaken ändras (updated), till exempel efter Analyse. */
function useLearning(id: string, tasteUpdated: string | null) {
  const [learning, setLearning] = useState<CampaignLearning | null>(null);
  const [error, setError] = useState<string | null>(null);

  // En annan kampanj: visa inte den förra kampanjens siffror.
  useEffect(() => setLearning(null), [id]);

  useEffect(() => {
    if (tasteUpdated === null) return;
    let alive = true;
    setError(null);
    api.campaign.profile
      .learning(id)
      .then((d) => alive && setLearning(d))
      .catch((err) => alive && setError(message(err)));
    return () => {
      alive = false;
    };
  }, [id, tasteUpdated]);

  return { learning, error };
}

/** Appens ändringar. Laddas som /learning: en gång när smaken har laddats och igen när den ändras. reload efter Ångra. */
function useChanges(id: string, tasteUpdated: string | null) {
  const [changes, setChanges] = useState<ProfileChanges | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => setChanges(null), [id]);

  useEffect(() => {
    if (tasteUpdated === null) return;
    let alive = true;
    setError(null);
    api.campaign.profile
      .changes(id)
      .then((d) => alive && setChanges(d))
      .catch((err) => alive && setError(message(err)));
    return () => {
      alive = false;
    };
  }, [id, tasteUpdated, attempt]);

  // En runda kan spara ändringar medan fliken är öppen: läs listan var 60:e sekund.
  useEffect(() => {
    if (tasteUpdated === null) return;
    const timer = setInterval(() => {
      api.campaign.profile
        .changes(id)
        .then(setChanges)
        .catch(() => undefined); // nästa varv försöker igen
    }, CHANGES_POLL_MS);
    return () => clearInterval(timer);
  }, [id, tasteUpdated]);

  return { changes, error, reload: () => setAttempt((n) => n + 1) };
}

/** Felet från ett anrop, och knappen det hör till. */
type ActError = { kind: Busy; text: string };

/** Felet från starten av efterlikna, annars null. */
const efterliknaError = (error: ActError | null) => (error?.kind === "efterlikna" ? error.text : null);
/** Felet från smakens knappar, annars null. */
const tasteError = (error: ActError | null) => (error && error.kind !== "efterlikna" ? error.text : null);

/** Raden under smakens knappar. Efterlikna har sin egen rad under sin knapp, med sitt eget fel. */
function tasteStatus(data: TasteData, error: ActError | null) {
  const making = data.efterlikna?.state === "running";
  return { running: Boolean(data.running) && !making, error: tasteError(error) ?? data.error ?? null };
}

/** Learning: vad appen har lärt sig (regler och exempel från andras virala klipp) och hur det går (ja per vecka,
 * nej-orsaker och visningar). Här finns också knapparna som hämtar och analyserar de virala klippen. */
export function CampaignTaste({ id }: { id: string }) {
  const { data, setData, loadError, retry } = useTaste(id);
  const tasteUpdated = data ? (data.taste?.updated ?? "") : null;
  const { learning, error: learningError } = useLearning(id, tasteUpdated);
  const [error, setError] = useState<ActError | null>(null);
  const [busy, setBusy] = useState<Busy>(null);
  const [recreating, setRecreating] = useState<string | null>(null);

  /** Ett anrop i taget. true när det gick. */
  async function act(kind: Exclude<Busy, null>, call: () => Promise<TasteData>) {
    setBusy(kind);
    setError(null);
    try {
      const next = await call();
      setData((prev) => ({ ...prev, ...next })); // 202-svaren saknar text och error
      return true;
    } catch (err) {
      setError({ kind, text: message(err) });
      return false;
    } finally {
      setBusy(null);
    }
  }

  if (!data) return <Loading error={loadError} onRetry={retry} />;

  const spin = (kind: Busy) => busy === kind && <Loader2 className="animate-spin" aria-hidden />;
  const { taste, clips, text, running = false } = data;
  const blocked = busy !== null || running;

  return (
    <div className="space-y-8">
      <p className="max-w-[760px] text-sm text-muted-foreground">
        What the app has learned, and how it is going. The app finds other people&apos;s viral clips in the niche, finds
        where each clip comes from in the original stream, and works out how it was made. Claude gets the rules and
        examples when it picks clips.
      </p>

      <section className="flex flex-wrap items-end gap-x-6 gap-y-4">
        <Button onClick={() => act("collect", () => api.campaign.profile.collectViral(id))} disabled={blocked}>
          {spin("collect")}
          Fetch viral clips
        </Button>
        <LinkForm
          busy={busy}
          blocked={blocked}
          onAdd={(url, views) => act("link", () => api.campaign.profile.addViralLink(id, url, views))}
        />
        <Button
          variant="outline"
          onClick={() => act("analyse", () => api.campaign.profile.analyseTaste(id))}
          disabled={blocked || clips.length === 0}
        >
          {busy === "analyse" ? spin("analyse") : <Sparkles aria-hidden />}
          Analyse
        </Button>
      </section>
      <JobStatus {...tasteStatus(data, error)} />

      <TasteRules taste={taste} text={text} />
      <AppChanges id={id} tasteUpdated={tasteUpdated} />
      <Progress id={id} learning={learning} error={learningError} />

      <section className="space-y-3">
        <h2 className="text-[13px] text-muted-foreground">Recreate viral moments</h2>
        <p className="max-w-[760px] text-sm text-muted-foreground">
          Makes your own clips of the most viewed viral moments in a VOD, in a viral format. The VOD must be downloaded
          and transcribed, and its viral clips found. Nothing is posted: the clips wait in To review.
        </p>
        <EfterliknaForm
          id={id}
          busy={busy}
          blocked={blocked}
          onStart={(body) => act("efterlikna", () => api.campaign.profile.efterlikna(id, body))}
        />
        <EfterliknaStatus job={data.efterlikna} error={efterliknaError(error)} />
      </section>

      <Outliers
        clips={clips}
        blocked={blocked}
        busyUrl={busy === "recreate" ? recreating : null}
        onRecreate={(url) => {
          setRecreating(url);
          // 202 utan smaken: running gör att sidan läser smaken tills jobbet är klart
          void act("recreate", () => api.campaign.profile.recreate(id, url).then(() => ({ ...data, running: true })));
        }}
      />
      <OtherWinners profileId={id} />
    </div>
  );
}

/** Working… medan ett bakgrundsjobb körs, annars felet från anropet eller jobbet. */
function JobStatus({ running, error }: { running: boolean; error: string | null }) {
  if (running) {
    return (
      <p role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
        <Loader2 className="size-4 animate-spin" aria-hidden /> Working… Downloading and measuring can take several
        minutes.
      </p>
    );
  }
  if (!error) return null;
  return (
    <p role="alert" className="max-w-[640px] text-sm text-bad">
      {error}
    </p>
  );
}

/** Medan smaken laddas, eller felet med Try again. */
function Loading({ error, onRetry }: { error: string | null; onRetry: () => void }) {
  if (error) {
    return (
      <div role="alert" className="max-w-[640px] space-y-3 text-sm">
        <p className="text-bad">{error}</p>
        <Button variant="outline" size="sm" onClick={onRetry}>
          <RotateCw aria-hidden />
          Try again
        </Button>
      </div>
    );
  }
  return (
    <p className="flex items-center gap-2 text-sm text-muted-foreground">
      <Loader2 className="size-4 animate-spin" aria-hidden /> Loading…
    </p>
  );
}

/** Fält för en egen länk och visningarna. Fälten töms när klippet är tillagt. */
function LinkForm({
  busy,
  blocked,
  onAdd,
}: {
  busy: Busy;
  blocked: boolean;
  onAdd: (url: string, views?: number) => Promise<boolean>;
}) {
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
        <Input value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://www.tiktok.com/@…" className="w-72" />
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

/** Formaten att välja bland. Tom lista tills de är hämtade, och felet när de inte gick att hämta. */
function useFormats(id: string) {
  const [formats, setFormats] = useState<FormatChoice[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    api.campaign.profile
      .formats(id)
      .then((list) => alive && setFormats(list))
      .catch((err) => alive && setError(message(err)));
    return () => {
      alive = false;
    };
  }, [id]);

  return { formats, error };
}

type EfterliknaBody = { vod_id: string; format: string; max: number; game: string | null };
/** Fälten som de står i formuläret. */
type EfterliknaFields = { vod: string; format: string; max: string; game: string };

/** true när fältet har något som inte är ett VOD-id. Ett tomt fält är inte fel. */
const badVod = ({ vod }: EfterliknaFields) => vod.trim() !== "" && !VOD_ID.test(vod.trim());

/** Det som skickas när fälten är rätt ifyllda, annars null. */
function efterliknaBody(fields: EfterliknaFields): EfterliknaBody | null {
  const vod_id = fields.vod.trim();
  const max = parseMax(fields.max);
  if (!VOD_ID.test(vod_id)) return null;
  if (!fields.format) return null;
  return max === null ? null : { vod_id, format: fields.format, max, game: fields.game.trim() || null };
}

/** Listan med format. Ett format som kampanjen inte tillåter går inte att välja. */
function FormatSelect({ formats, value, onPick }: { formats: FormatChoice[]; value: string; onPick: (name: string) => void }) {
  return (
    <NativeSelect value={value} onChange={(e) => onPick(e.target.value)} className="w-64">
      {formats.map((f) => (
        <option key={f.name} value={f.name} disabled={f.blocked}>
          {f.blocked ? `${f.title} (needs a headline)` : f.title}
        </option>
      ))}
    </NativeSelect>
  );
}

/** VOD, format, högst antal klipp och spelet. Förvalt är det första formatet som kampanjen tillåter, och 5 klipp.
 * Spelet är valfritt och blir en hashtag i klippens caption. */
function EfterliknaForm({
  id,
  busy,
  blocked,
  onStart,
}: {
  id: string;
  busy: Busy;
  blocked: boolean;
  onStart: (body: EfterliknaBody) => Promise<boolean>;
}) {
  const { formats, error } = useFormats(id);
  const [vod, setVod] = useState("");
  const [picked, setPicked] = useState("");
  const [max, setMax] = useState("5");
  const [game, setGame] = useState("");
  const firstAllowed = formats.find((f) => !f.blocked)?.name ?? "";
  const fields = { vod, format: picked || firstAllowed, max, game };
  const body = efterliknaBody(fields);

  if (error) {
    return (
      <p role="alert" className="text-sm text-bad">
        The formats could not be loaded. {error}
      </p>
    );
  }
  return (
    <form
      className="flex flex-wrap items-end gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        if (body && !blocked) void onStart(body);
      }}
    >
      <label className="block space-y-1">
        <span className="block text-[13px] text-muted-foreground">VOD ID</span>
        <Input value={vod} onChange={(e) => setVod(e.target.value)} placeholder="2925991945" className="w-44" aria-invalid={badVod(fields)} />
      </label>
      <label className="block space-y-1">
        <span className="block text-[13px] text-muted-foreground">Format</span>
        <FormatSelect formats={formats} value={fields.format} onPick={setPicked} />
      </label>
      <label className="block space-y-1">
        <span className="block text-[13px] text-muted-foreground">Max clips</span>
        <Input value={max} onChange={(e) => setMax(e.target.value)} inputMode="numeric" className="w-24" aria-invalid={parseMax(max) === null} />
      </label>
      <label className="block space-y-1">
        <span className="block text-[13px] text-muted-foreground">Game (optional)</span>
        <Input value={game} onChange={(e) => setGame(e.target.value)} placeholder="Arc Raiders" maxLength={80} className="w-44" />
      </label>
      <Button type="submit" disabled={blocked || !body}>
        {busy === "efterlikna" && <Loader2 className="animate-spin" aria-hidden />}
        Make clips
      </Button>
    </form>
  );
}

/** Det senaste efterlikna-jobbet: arbetar, klart med antal klipp, eller felet. error är felet från starten. */
function EfterliknaStatus({ job, error }: { job?: EfterliknaJob | null; error: string | null }) {
  if (error) {
    return (
      <p role="alert" className="text-sm text-bad">
        {error}
      </p>
    );
  }
  if (!job) return null;
  const from = `VOD ${job.vod_id} in the format ${job.title}`;
  if (job.state === "running") {
    return (
      <p role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
        <Loader2 className="size-4 shrink-0 animate-spin" aria-hidden /> Making clips from {from}… Cutting and rendering
        can take several minutes.
      </p>
    );
  }
  const numbers = numbersText(job);
  if (job.state === "error") {
    return (
      <p role="alert" className="text-sm text-bad">
        The job for {from} stopped: {job.error} {numbers}
      </p>
    );
  }
  return (
    <p role="status" className="text-sm">
      Done with {from}: {numbers}{" "}
      {job.made > 0 && (
        <Link href="/queue?tab=granska" className="underline underline-offset-4">
          Open To review
        </Link>
      )}
    </p>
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
  return (
    <section>
      <h2 className="mb-3 text-[13px] text-muted-foreground">Outliers</h2>
      {clips.length === 0 ? (
        <p className="text-sm text-muted-foreground">No viral clips yet. Press Fetch viral clips, or add a link.</p>
      ) : (
        <ol className="divide-y divide-line rounded-[10px] border border-line bg-panel">
          {clips.map((c) => (
            <li key={c.id} className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1 px-4 py-3 text-sm" data-viral={c.id}>
              <div className="min-w-0 space-y-0.5">
                <a href={c.url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 font-medium hover:underline">
                  <span className="truncate">{c.title || c.url}</span> <ExternalLink className="size-3 shrink-0" aria-hidden />
                </a>
                <p className="text-xs text-muted-foreground">{whereText(c)}</p>
              </div>
              <p className="shrink-0 text-xs text-muted-foreground">
                {viewsText(c)}
                {c.outlier != null && <span className="ml-2 font-semibold text-foreground">{c.outlier.toFixed(1)}x</span>}
                {c.recreated ? (
                  <span className="ml-3 font-medium text-foreground">Recreated</span>
                ) : (
                  c.location && (
                    <Button size="sm" variant="outline" className="ml-3" disabled={blocked} onClick={() => onRecreate(c.url)}>
                      {busyUrl === c.url ? <Loader2 className="animate-spin" aria-hidden /> : <RotateCw aria-hidden />}
                      Recreate
                    </Button>
                  )
                )}
              </p>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

/** Smakreglerna och texten som Claude får. */
function TasteRules({ taste, text }: { taste: Taste | null; text?: string }) {
  return (
    <section className="max-w-[760px]">
      <h2 className="mb-3 text-[13px] text-muted-foreground">Taste rules</h2>
      {!taste ? (
        <p className="text-sm text-muted-foreground">Not analysed yet. Press Analyse when the list has clips.</p>
      ) : (
        <div className="space-y-4 text-sm">
          <ul className="list-disc space-y-1 pl-5">
            {taste.rules.map((rule) => (
              <li key={rule}>{rule}</li>
            ))}
          </ul>
          <div className="rounded-[10px] border border-line bg-panel px-4 py-3">
            <h3 className="mb-1 text-[13px] text-muted-foreground">What Claude gets</h3>
            <p className="whitespace-pre-line">{text || taste.summary_en}</p>
          </div>
          <p className="text-xs text-muted-foreground">
            From {taste.clip_ids.length} {taste.clip_ids.length === 1 ? "clip" : "clips"}, updated {new Date(taste.updated).toLocaleString("en-GB")}.
          </p>
        </div>
      )}
    </section>
  );
}

const dateText = (iso: string) => new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short" });
const pctText = (pct: number | null) => (pct == null ? "–" : `${Math.round(pct)}%`);
const seconds = (s: number | null) => (s == null ? null : `${s.toFixed(1)} s`);

/** Exemplen, andel ja per vecka, nej-orsakerna och visningarna. Medan de laddas syns inget; ett fel får en rad. */
function Progress({ id, learning, error }: { id: string; learning: CampaignLearning | null; error: string | null }) {
  if (error) {
    return (
      <p role="alert" className="text-sm text-bad">
        How it is going could not be loaded. {error}
      </p>
    );
  }
  if (!learning) return null;
  return (
    <>
      <Examples examples={learning.examples} />
      <YesRate weeks={learning.yes_rate_weeks} />
      {learning.recreated ? (
        <p className="text-sm text-muted-foreground">
          Recreated clips (not counted above): {learning.recreated.made} made, {learning.recreated.yes} yes,{" "}
          {learning.recreated.rejected} rejected
        </p>
      ) : null}
      <RejectReasons reasons={learning.reject_reasons} />
      <Views id={id} views={learning.views} />
    </>
  );
}

const whenText = (iso: string) =>
  new Date(iso).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
/** Ett värde i profilen som text. Listor (hashtags) med kommatecken, inget värde som ett streck. */
function valueText(value: unknown): string {
  if (Array.isArray(value)) return value.length ? value.join(", ") : "–";
  if (value == null || value === "") return "–";
  return typeof value === "object" ? JSON.stringify(value) : String(value);
}
/** När ändringen gjordes, och om den är ångrad eller ändrad av dig. */
function changeState(c: ProfileChange): string {
  const made = `Changed ${whenText(c.at)}`;
  if (c.status === "undone") return `${made} · undone${c.undone_at ? ` ${whenText(c.undone_at)}` : ""}`;
  if (c.status === "changed_by_you") return `${made} · you have changed it yourself`;
  if (c.status === "replaced") return `${made} · replaced by a newer change`;
  return made;
}

/** Inställningar som appen själv ändrade, med Ångra. Utan ändringar: hur många klipp som är mätta av de som behövs. */
function AppChanges({ id, tasteUpdated }: { id: string; tasteUpdated: string | null }) {
  const { changes, error, reload } = useChanges(id, tasteUpdated);
  const [undoing, setUndoing] = useState<number | null>(null);
  const [notes, setNotes] = useState<Record<number, { text: string; bad: boolean }>>({});

  useEffect(() => setNotes({}), [id]);

  async function undo(c: ProfileChange) {
    setUndoing(c.id);
    try {
      const res = await api.campaign.profile.undoChange(id, c.id);
      setNotes((n) => ({ ...n, [c.id]: { text: res.message, bad: false } }));
      reload();
    } catch (err) {
      setNotes((n) => ({ ...n, [c.id]: { text: message(err), bad: true } }));
    } finally {
      setUndoing(null);
    }
  }

  if (error) {
    return (
      <p role="alert" className="text-sm text-bad">
        The app&apos;s changes could not be loaded. {error}
      </p>
    );
  }
  if (!changes) return null;
  const { measured, needed } = changes.progress;
  const empty = `Collecting, ${measured} of ${needed} clips. The app changes a setting when ${needed} measured clips show the same pattern.`;
  return (
    <Part title="Changes the app made" empty={changes.changes.length ? null : empty}>
      <ol className="divide-y divide-line rounded-[10px] border border-line bg-panel">
        {changes.changes.map((c) => (
          <ChangeRow key={c.id} change={c} note={notes[c.id]} undoing={undoing} onUndo={() => undo(c)} />
        ))}
      </ol>
    </Part>
  );
}

/** En ändring: nyckel, gammalt och nytt värde, varför, tid och Ångra medan den gäller. note är svaret på Ångra. */
function ChangeRow({ change: c, note, undoing, onUndo }: {
  change: ProfileChange;
  note?: { text: string; bad: boolean };
  undoing: number | null;
  onUndo: () => void;
}) {
  return (
    <li className="flex flex-wrap items-start justify-between gap-x-6 gap-y-2 px-4 py-3 text-sm">
      <div className="min-w-0 space-y-1">
        <p>
          <span className="font-medium">{c.key}</span>: {valueText(c.old_value)} &rarr; {valueText(c.new_value)}
        </p>
        {c.why && <p>Why: {c.why}</p>}
        <p className="text-xs text-muted-foreground">{changeState(c)}</p>
        {note && (
          <p role={note.bad ? "alert" : "status"} className={note.bad ? "text-xs text-bad" : "text-xs"}>
            {note.text}
          </p>
        )}
      </div>
      {c.status === "active" && (
        <Button variant="outline" size="sm" onClick={onUndo} disabled={undoing !== null}>
          {undoing === c.id ? <Loader2 className="animate-spin" aria-hidden /> : <Undo2 aria-hidden />}
          Undo
        </Button>
      )}
    </li>
  );
}

/** Rubrik och innehåll, eller en kort text när det är tomt. */
function Part({ title, empty, children, extra }: { title: string; empty: string | null; children: ReactNode; extra?: ReactNode }) {
  return (
    <section className="max-w-[760px]">
      <div className="mb-3 flex items-baseline justify-between gap-4">
        <h2 className="text-[13px] text-muted-foreground">{title}</h2>
        {extra}
      </div>
      {empty ? <p className="text-sm text-muted-foreground">{empty}</p> : children}
    </section>
  );
}

/** Mätta drag i ett exempel: längd, första klippet, payoff och text i början. */
function traitsText(e: TasteExample): string {
  const parts = [
    seconds(e.length_s) && `${seconds(e.length_s)} long`,
    seconds(e.first_cut_s) && `first cut at ${seconds(e.first_cut_s)}`,
    seconds(e.payoff_s) && `payoff at ${seconds(e.payoff_s)}`,
    e.hook_text && `text hook "${e.hook_text}"`,
  ];
  return parts.filter(Boolean).join(" · ");
}

/** Exemplen Claude får: orden i strömmen, dragen och varför. Utan titel, som i smakfilen. */
function Examples({ examples }: { examples: TasteExample[] }) {
  return (
    <Part title="Examples Claude learns from" empty={examples.length ? null : "No examples yet. Press Analyse to make them."}>
      <ol className="divide-y divide-line rounded-[10px] border border-line bg-panel">
        {examples.map((e) => (
          <li key={e.id} className="space-y-1 px-4 py-3 text-sm">
            <p className="text-xs text-muted-foreground">
              {[SOURCES[e.source] ?? e.source, e.views != null && `${num.format(e.views)} views`, traitsText(e)].filter(Boolean).join(" · ")}
            </p>
            {e.transcript && <p className="italic">&ldquo;{e.transcript}&rdquo;</p>}
            {e.why && <p>Why: {e.why}</p>}
          </li>
        ))}
      </ol>
    </Part>
  );
}

/** Robins ja och nej per vecka, med en stapel för andelen ja. */
function YesRate({ weeks }: { weeks: CampaignLearning["yes_rate_weeks"] }) {
  const answered = weeks.some((w) => w.yes + w.no > 0);
  return (
    <Part title="Yes per week (last 8 weeks)" empty={answered ? null : "No clips approved or rejected in the last 8 weeks."}>
      <ol className="space-y-1.5 text-sm">
        {weeks.map((w) => (
          <li key={w.week} className="grid grid-cols-[110px_1fr] items-center gap-x-3 gap-y-0.5 sm:grid-cols-[110px_1fr_150px]">
            <span className="text-muted-foreground">Week of {dateText(w.week)}</span>
            <span className="h-2 overflow-hidden rounded-full bg-line" aria-hidden>
              <span className="block h-full rounded-full bg-good" style={{ width: `${w.yes_pct ?? 0}%` }} />
            </span>
            <span className="col-start-2 tabular-nums sm:col-start-auto sm:text-right">
              {pctText(w.yes_pct)} <span className="text-muted-foreground">({w.yes} yes, {w.no} no)</span>
            </span>
          </li>
        ))}
      </ol>
    </Part>
  );
}

/** Antal nej per orsak. */
function RejectReasons({ reasons }: { reasons: CampaignLearning["reject_reasons"] }) {
  return (
    <Part title="Why clips were rejected" empty={reasons.length ? null : "No reasons yet. Pick a reason when you reject a clip."}>
      <ul className="flex flex-wrap gap-2 text-sm">
        {reasons.map((r) => (
          <li key={r.reason} className="rounded-full border border-line bg-panel px-3 py-1">
            {r.reason} <span className="ml-1 font-semibold tabular-nums">{r.count}</span>
          </li>
        ))}
      </ul>
    </Part>
  );
}

/** Kampanjens inlägg med visningar och likes, nyast först, och en länk till Stats. */
function Views({ id, views }: { id: string; views: CampaignLearning["views"] }) {
  const stats = (
    <Link href={`/log?kampanj=${id}`} className="inline-flex items-center gap-1 text-sm underline underline-offset-4">
      <BarChart3 className="size-3.5" aria-hidden /> Open Stats
    </Link>
  );
  return (
    <Part title="Views" empty={views.length ? null : "No posts yet. Views show here when a clip is posted."} extra={stats}>
      <ol className="divide-y divide-line rounded-[10px] border border-line bg-panel">
        {views.map((v) => (
          <li key={`${v.clip_id}-${v.platform}-${v.url}`} className="flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1 px-4 py-3 text-sm">
            <div className="min-w-0 space-y-0.5">
              <a href={v.url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 font-medium hover:underline">
                <span className="truncate">{v.title || v.url}</span> <ExternalLink className="size-3 shrink-0" aria-hidden />
              </a>
              <p className="text-xs text-muted-foreground">
                {[PLATFORM_LABEL[v.platform] ?? v.platform, v.created && dateText(v.created)].filter(Boolean).join(" · ")}
              </p>
            </div>
            <p className="shrink-0 text-xs text-muted-foreground tabular-nums">
              {v.views != null ? `${num.format(v.views)} views` : "views not in yet"}
              {v.likes != null && ` · ${num.format(v.likes)} likes`}
            </p>
          </li>
        ))}
      </ol>
    </Part>
  );
}
