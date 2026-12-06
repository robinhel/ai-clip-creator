"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { AlertTriangle, FolderOpen, Link2, Loader2, Upload, X } from "lucide-react";
import { ProblemFix, readyText } from "@/components/CampaignsClient";
import { LiveChannelCard } from "@/components/LiveChannelCard";
import { LiveWatch } from "@/components/LiveWatch";
import { isActive } from "@/components/ProjectCard";
import { api } from "@/lib/api";
import { DEMO, DEMO_OFF } from "@/lib/demo";
import { campaignLabel, NO_CAMPAIGN } from "@/lib/campaignName";
import { handOverFiles } from "@/lib/handoff";
import { runningCampaigns, setSelectedCampaign } from "@/lib/selectedCampaign";
import { finishCost } from "@/lib/transcription";
import { parseLinkInput } from "@/lib/linkInput";
import { QUERY_MAX, queryProblem } from "@/lib/moments";
import { clock, cn, duration, parseClock, serverTime } from "@/lib/utils";
import type { CampaignProfile, CampaignRunInfo, LinkInfo, RunMode, StreamInfo, VodInfo } from "@/lib/types";

const FOCUS_MAX = 300;
const RUNS_POLL_MS = 5000;
const SHOWN_PROJECTS = 6;
const VIDEO_TYPES = [".mp4", ".mov", ".m4v", ".webm", ".mkv"];
/** Vänta så länge efter sista tangenten innan länken skickas till servern. */
const LINK_WAIT_MS = 400;
const gb = new Intl.NumberFormat("en-US", { maximumFractionDigits: 1 });

/** Sökfältet i läget Search for something, med förslagen som knappar. */
function SearchQuery({ query, ideas, onChange }: { query: string; ideas: string[]; onChange: (q: string) => void }) {
  return (
    <div className="mt-3 text-left">
      <label className="block">
        <span className="flex justify-between text-[13px] text-muted-foreground">
          Search for
          <span className={cn("tabular-nums", query.trim().length > QUERY_MAX && "text-bad")}>
            {query.trim().length} / {QUERY_MAX}
          </span>
        </span>
        <input
          value={query}
          onChange={(e) => onChange(e.target.value)}
          placeholder="For example: rage, clutch, when he laughs"
          className="mt-1 w-full rounded-xl border border-line bg-panel px-3.5 py-2.5 text-sm outline-none placeholder:text-muted-foreground focus:border-brand"
        />
      </label>
      {ideas.length > 0 && (
        <div className="mt-2 flex flex-wrap gap-1.5" aria-label="Search ideas">
          {ideas.map((idea) => (
            <button
              key={idea}
              type="button"
              onClick={() => onChange(idea)}
              className="rounded-full border border-line px-2.5 py-1 text-xs text-muted-foreground hover:text-foreground"
            >
              {idea}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

/** Ett hinder före start. Med en länk till stället där det rättas, när det finns ett. */
type Blocker = { text: string; href?: string; linkText?: string };

/** Nycklar läggs in under Inställningar. Texten kommer från servern, till exempel "Berget-nyckeln (BERGET_API_KEY) saknas. Lägg in den under Inställningar. Den behövs för transkriberingen." */
const isKeyProblem = (text: string) => /API_KEY|nyckel|key/i.test(text);

function KeyFix({ problem }: { problem: string }) {
  if (!isKeyProblem(problem)) return null;
  return (
    <>
      {" "}
      <Link href="/settings" className="font-medium underline underline-offset-4 hover:text-foreground">
        Add the key in Settings
      </Link>
    </>
  );
}

function Chip({ label, children, warn }: { label: string; children: React.ReactNode; warn?: boolean }) {
  return (
    <label
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full border border-line bg-panel py-1 pr-1.5 pl-3 text-[13px] text-muted-foreground focus-within:border-brand",
        warn && "border-[#5a4416]"
      )}
    >
      {label}
      {children}
    </label>
  );
}

// Fält som ser ut som text i chipet tills man klickar.
const chipField =
  "rounded-full bg-transparent px-1.5 py-0.5 font-medium text-foreground outline-none hover:bg-white/5 focus:bg-white/5";

const streamDay = new Intl.DateTimeFormat("en-US", { day: "numeric", month: "short" });
/** Twitch kan sakna datumet; då sorteras streamen sist bland de nyaste. */
const streamTime = (s: StreamInfo) => (s.created_at ? serverTime(s.created_at) : 0);

function streamTag(s: StreamInfo): { text: string; tone: string } | null {
  if (s.run_id == null || !s.run_status) return null;
  if (s.run_cancelled) return { text: "Cancelled", tone: "bg-black/70" };
  if (s.run_status === "failed") return { text: "Failed", tone: "bg-bad font-semibold text-white" };
  if (s.run_status === "done") return { text: `Done, ${s.clip_count} ${s.clip_count === 1 ? "clip" : "clips"}`, tone: "bg-black/70" };
  return { text: "Running", tone: "bg-brand text-white" };
}

type StreamSort = "best" | "new";

/** Bäst att klippa: betyg fallande, streams med projekt och live sist, nyast först vid lika. */
function sortStreams(list: StreamInfo[], by: StreamSort): StreamInfo[] {
  const newest = (a: StreamInfo, b: StreamInfo) => streamTime(b) - streamTime(a);
  if (by === "new") return [...list].sort(newest);
  const late = (s: StreamInfo) => (s.run_id != null || s.live ? 1 : 0);
  return [...list].sort((a, b) => late(a) - late(b) || (b.score ?? 0) - (a.score ?? 0) || newest(a, b));
}

/**
 * En stream. Klick på kortet fyller i fältet, eller öppnar projektet om streamen redan har ett.
 * Hämta klipp startar direkt när det går, annars fyller den i fältet så att hindren syns under knappen.
 */
function StreamCard({
  stream: s,
  selected,
  onPick,
  onFetch,
  busy,
  error,
}: {
  stream: StreamInfo;
  selected: boolean;
  onPick: (vodId: string) => void;
  onFetch: (stream: StreamInfo) => void;
  busy: boolean;
  error?: string;
}) {
  const tag = s.live
    ? { text: "Live", tone: "bg-bad font-semibold text-white" }
    : s.recommended
      ? { text: "Recommended", tone: "bg-brand font-semibold text-white" }
      : streamTag(s);
  const body = (
    <>
      <div className="relative aspect-video w-full bg-[#1f1f26]">
        {s.thumbnail_url ? (
          // eslint-disable-next-line @next/next/no-img-element -- Twitch-bild.
          <img src={s.thumbnail_url} alt="" className="h-full w-full object-cover" />
        ) : (
          <div className="grid h-full place-content-center gap-0.5 text-center text-xs text-muted-foreground">
            <span>No image yet</span>
            <span className="text-[11px] tabular-nums">VOD {s.vod_id}</span>
          </div>
        )}
        {tag && <span className={cn("absolute top-1.5 left-1.5 rounded-md px-1.5 py-0.5 text-[11px]", tag.tone)}>{tag.text}</span>}
        <span className="absolute right-1.5 bottom-1.5 rounded-md bg-black/70 px-1.5 text-[11px] tabular-nums">{clock(s.duration_s)}</span>
      </div>
      <div className="flex w-full gap-2.5 px-2.5 pt-2 text-left">
        {s.score != null && (
          // Neutral färg: betyget säger hur bra streamen är att klippa, inte att något är fel.
          <p className="shrink-0 text-center" aria-label={`Score ${s.score} of 100`}>
            <span data-score className="block text-lg leading-none font-extrabold text-foreground tabular-nums">
              {s.score}
            </span>
            <span className="text-[10px] text-muted-foreground">score</span>
          </p>
        )}
        <div className="min-w-0 space-y-0.5">
          <p className="line-clamp-2 text-[13px] leading-snug font-medium break-words">{s.title}</p>
          <p className="truncate text-xs text-muted-foreground">
            {[s.game, s.created_at && streamDay.format(streamTime(s))].filter(Boolean).join(", ")}
          </p>
          {s.reason && <p className="line-clamp-2 text-xs text-muted-foreground">{s.reason}</p>}
          {s.live && <p className="text-xs text-warn">The stream is live. Wait until it ends.</p>}
        </div>
      </div>
    </>
  );
  const box = cn(
    "flex w-52 shrink-0 snap-start flex-col overflow-hidden rounded-xl border bg-panel transition-colors hover:border-[#3a3a44]",
    selected || s.recommended ? "border-brand" : "border-line",
    s.recommended && "ring-2 ring-brand/30",
    s.live && "opacity-75 hover:border-line"
  );
  const area = "flex w-full flex-col focus-visible:outline-2 focus-visible:outline-brand";
  const action =
    "inline-flex h-8 w-full items-center justify-center gap-1.5 rounded-lg text-[13px] font-medium focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand disabled:cursor-not-allowed disabled:opacity-50";
  return (
    <div className={box} data-vod={s.vod_id} data-recommended={s.recommended || undefined}>
      {s.run_id != null ? (
        <Link href={`/runs/${s.run_id}`} className={area}>
          {body}
        </Link>
      ) : (
        <button type="button" disabled={s.live} onClick={() => onPick(s.vod_id)} className={cn(area, s.live && "cursor-not-allowed")}>
          {body}
        </button>
      )}
      <div className="mt-auto space-y-1.5 px-2.5 pt-2 pb-2.5">
        {s.run_id != null ? (
          <Link href={`/runs/${s.run_id}`} className={cn(action, "border border-line hover:bg-white/5")}>
            Open the project
          </Link>
        ) : (
          <button
            type="button"
            disabled={s.live || busy}
            title={s.live ? "The stream is live. Wait until it ends." : undefined}
            onClick={() => onFetch(s)}
            className={cn(action, "bg-[#fafafa] text-[#111] hover:bg-white")}
          >
            {busy && <Loader2 className="size-3.5 animate-spin" aria-hidden />}
            {busy ? "Starting…" : "Get clips"}
          </button>
        )}
        {error && (
          <p role="alert" className="text-xs break-words text-[#fca5a5]">
            {error}
          </p>
        )}
      </div>
    </div>
  );
}

/** Videofilerna bland de indragna. Andra filer tas inte med. */
function videoFiles(list: FileList | null): File[] {
  return Array.from(list ?? []).filter((f) => VIDEO_TYPES.some((type) => f.name.toLowerCase().endsWith(type)));
}

/**
 * Create clips: klistra in en länk eller dra in en egen video (beslut 18), sedan Live clips och kampanjens senaste streams.
 * Länken hamnar alltid i den valda kampanjen (beslut 16). Passar inte kanalen säger servern det när projektet startar.
 */
export function NewClipBox({ campaign }: { campaign: string }) {
  const router = useRouter();
  // General tar alla kanaler och länkar, och har ingen profil att vara redo.
  const general = campaign === NO_CAMPAIGN;
  const [link, setLink] = useState("");
  const [vod, setVod] = useState<VodInfo | null>(null);
  const [vodError, setVodError] = useState<string | null>(null);
  const [vodLoading, setVodLoading] = useState(false);
  // En videolänk som inte är en Twitch-VOD.
  const [linkVideo, setLinkVideo] = useState<LinkInfo | null>(null);
  const [linkError, setLinkError] = useState<string | null>(null);
  const [linkLoading, setLinkLoading] = useState(false);
  const [profiles, setProfiles] = useState<CampaignProfile[]>([]);
  const [runs, setRuns] = useState<CampaignRunInfo[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [streams, setStreams] = useState<StreamInfo[] | null>(null);
  const [streamsError, setStreamsError] = useState(false);
  const [streamSort, setStreamSort] = useState<StreamSort>("best");
  // Gammal server utan betyg: listan som servern skickar, nyast först.
  const scored = streams?.some((s) => s.score != null) ?? false;
  const shownStreams = streams && scored ? sortStreams(streams, streamSort) : streams;
  const [dragging, setDragging] = useState(false);
  const [fileError, setFileError] = useState<string | null>(null);
  // Hämta klipp på ett streamkort: vilken stream som startar, och felet per stream.
  const [quickBusy, setQuickBusy] = useState<string | null>(null);
  const [quickErrors, setQuickErrors] = useState<Record<string, string>>({});

  const [game, setGame] = useState("");
  const [minS, setMinS] = useState("");
  const [maxS, setMaxS] = useState("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [focus, setFocus] = useState("");
  const [mode, setMode] = useState<RunMode>("klipp");
  const [query, setQuery] = useState("");
  const [ideas, setIdeas] = useState<string[]>([]);
  const [starting, setStarting] = useState(false);
  const [startError, setStartError] = useState<string | null>(null);

  const parsed = parseLinkInput(link);
  const candidate = parsed.vodId;
  // Samma gräns som servern: 6–15 siffror.
  const vodId = candidate && /^\d{6,15}$/.test(candidate) ? candidate : null;
  const [pollTick, setPollTick] = useState(0);

  function loadStreams() {
    setStreamsError(false);
    api.campaign
      .streams()
      .then((list) => setStreams(general ? list : list.filter((s) => s.campaigns.includes(campaign))))
      .catch(() => setStreamsError(true));
  }

  const load = useCallback(() => {
    setLoadError(null);
    Promise.all([api.campaign.profiles(), api.campaign.runs.list()])
      .then(([p, r]) => {
        setProfiles(p);
        setRuns(r);
      })
      .catch((err) => setLoadError(err instanceof Error ? err.message : "Could not load the campaign"));
    // Egen hämtning: Twitch kan vara långsam, och ett fel här ska inte stoppa resten av sidan.
    loadStreams();
    // loadStreams läser bara campaign (och general, som följer campaign), som redan står i listan.
  }, [campaign]);

  useEffect(() => {
    load();
    // ?vod=<VOD-id> väljer VOD:en, till exempel från en kampanjsida.
    const wanted = new URLSearchParams(window.location.search).get("vod");
    if (wanted) setLink(wanted);
  }, [load]);

  // Läs om projekten var femte sekund medan något projekt pågår, också efter ett misslyckat anrop.
  const anyActive = runs?.some(isActive) ?? false;
  useEffect(() => {
    if (!anyActive) return;
    const timer = setTimeout(() => {
      api.campaign.runs
        .list()
        .then(setRuns)
        .catch(() => {})
        .finally(() => setPollTick((t) => t + 1));
    }, RUNS_POLL_MS);
    return () => clearTimeout(timer);
  }, [anyActive, pollTick]);

  // Hämta VOD:en så fort en giltig länk står i fältet. ?t= i länken blir starten.
  const linkStart = parsed.startS;
  useEffect(() => {
    if (!vodId) {
      setVod(null);
      setVodError(null);
      return;
    }
    let cancelled = false;
    setVodLoading(true);
    setVodError(null);
    setStartError(null);
    api.campaign
      .vod(vodId)
      .then((info) => {
        if (cancelled) return;
        setVod(info);
        setGame(info.game ?? "");
        setStart(linkStart ? clock(linkStart) : "");
        setEnd("");
      })
      .catch((err) => {
        if (cancelled) return;
        setVod(null);
        setVodError(err instanceof Error ? err.message : "Could not load the VOD");
      })
      .finally(() => !cancelled && setVodLoading(false));
    return () => {
      cancelled = true;
    };
  }, [vodId, linkStart]);

  // Hämta videon för en länk som inte är en Twitch-VOD, när Robin har slutat skriva.
  const linkUrl = parsed.url;
  useEffect(() => {
    setLinkVideo(null);
    setLinkError(null);
    if (!linkUrl) {
      setLinkLoading(false);
      return;
    }
    let cancelled = false;
    setLinkLoading(true);
    setStartError(null);
    const timer = setTimeout(() => {
      api.campaign
        .link(linkUrl)
        .then((info) => {
          if (cancelled) return;
          setLinkVideo(info);
          setGame("");
          setStart("");
          setEnd("");
        })
        .catch((err) => !cancelled && setLinkError(err instanceof Error ? err.message : "Could not load the video"))
        .finally(() => !cancelled && setLinkLoading(false));
    }, LINK_WAIT_MS);
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [linkUrl]);

  // Twitch-VOD:en eller videon från länken. Ordet i texterna följer med.
  const video: VodInfo | LinkInfo | null = vod ?? linkVideo;
  const what = linkVideo ? "video" : "VOD";
  const thing = linkVideo ? "video" : "stream";
  const profile = profiles.find((p) => p.name === campaign) ?? null;
  const vodGame = vod?.game ?? null;
  // Förslagen hämtas bara i sökläget. General har ingen kampanj att ta förslag från.
  useEffect(() => {
    if (mode !== "sok" || general) return setIdeas([]);
    let live = true;
    api.campaign.profile
      .searchIdeas(campaign, vodGame)
      .then((r) => live && setIdeas(r.ideas))
      .catch(() => live && setIdeas([]));
    return () => {
      live = false;
    };
  }, [mode, campaign, general, vodGame]);
  // Kanalen hör inte till den valda kampanjen. Starten går ändå, och servern säger vad som gäller.
  const fits = general || !video || video.campaigns.includes(campaign);
  // Kampanjer som passar kanalen, att byta till.
  const others = useMemo(
    () => runningCampaigns(profiles).filter((p) => p.name !== campaign && video?.campaigns.includes(p.name)),
    [profiles, video, campaign]
  );
  // Snabbläget: signalerna väljer, utan Claude. Då finns inget Leta efter och ingen Claude-kostnad.
  const fast = !!video?.fast_campaigns?.includes(campaign);

  useEffect(() => {
    setMinS(profile?.clip_min_s != null ? String(profile.clip_min_s) : "");
    setMaxS(profile?.clip_max_s != null ? String(profile.clip_max_s) : "");
  }, [profile]);

  // Servern kör ett projekt i taget. Det som pågår stoppar en ny start.
  const running = runs?.find(isActive);

  // Det som stoppar körningen, i den ordning det behöver rättas.
  const startS = start.trim() ? parseClock(start) : 0;
  const endS = end.trim() ? parseClock(end) : 0;
  const min = Number(minS);
  const max = Number(maxS);
  const blockers: Blocker[] = [];
  if (video) {
    // Serverns hinder (live-stream, SSD:n saknas). Äldre servrar skickar bara live.
    blockers.push(...(video.problems ?? (video.live ? ["The stream is live. Wait until it ends."] : [])).map((text) => ({ text })));
    if (running) {
      blockers.push({
        text:
          running.vod_id === video.vod_id
            ? `The ${thing} is already getting clips. Wait until it is done.`
            : `Another project is getting clips right now: ${running.title || running.vod_id}. The app does one at a time.`,
        href: `/runs/${running.run_id}`,
        linkText: "Open the project",
      });
    }
    if (profile && !profile.ready) {
      blockers.push({ text: `The campaign ${profile.streamer || profile.name} is not ready. Fix what is listed below.` });
    }
    if (!video.estimate.fits) {
      blockers.push({
        text: `Not enough disk. The ${what} needs ${gb.format(video.estimate.download_gb)} GB, but only ${gb.format(
          video.estimate.disk_free_gb
        )} GB is free. Free up space and try again.`,
      });
    }
    if (profile && profile.clip_min_s != null && profile.clip_max_s != null && (!Number.isInteger(min) || !Number.isInteger(max) || min < profile.clip_min_s || max > profile.clip_max_s || min >= max)) {
      blockers.push({
        text: `The clip length must be within ${profile.clip_min_s}–${profile.clip_max_s} s, and shortest must be less than longest.`,
      });
    }
    if (startS === null || endS === null) {
      blockers.push({ text: "Enter start and end as h:mm:ss, for example 1:05:00." });
    } else if (endS > 0 && (endS <= startS || endS > video.duration_s)) {
      blockers.push({ text: `The end must be after the start and within the ${what}'s length (${clock(video.duration_s)}).` });
    } else if (startS >= video.duration_s) {
      blockers.push({ text: `The start must be within the ${what}'s length (${clock(video.duration_s)}).` });
    }
    if (!fast && mode !== "sok" && focus.length > FOCUS_MAX) blockers.push({ text: `Look for can be at most ${FOCUS_MAX} characters.` });
    const badQuery = mode === "sok" ? queryProblem(query) : null;
    if (badQuery) blockers.push({ text: badQuery });
  }
  const canStart = !!video && (general || !!profile) && blockers.length === 0 && !starting;
  // Samma stream och kampanj är samma projekt. En ny körning hamnar i det projektet.
  const existing = video ? runs?.find((r) => r.vod_id === video.vod_id && r.profile === campaign) : undefined;

  async function handleStart() {
    if (!video || !canStart) return;
    setStarting(true);
    setStartError(null);
    try {
      const run = await api.campaign.runs.create({
        profile: campaign,
        // En videolänk skickar länken, en Twitch-VOD sitt id.
        ...(linkVideo ? { url: linkVideo.url } : { vod_id: video.vod_id }),
        game: game.trim() || undefined,
        start_s: startS ?? 0,
        end_s: endS ?? 0,
        focus: fast || mode === "sok" ? undefined : focus.trim() || undefined,
        min_s: minS ? min : undefined,
        max_s: maxS ? max : undefined,
        mode,
        query: mode === "sok" ? query.trim() : undefined,
      });
      router.push(`/runs/${run.id}`);
    } catch (err) {
      setStartError(err instanceof Error ? err.message : "Could not start the project. Try again.");
      setStarting(false);
    }
  }

  function pick(id: string) {
    setLink(id);
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  /** Hämta klipp på kortet: startar direkt med kampanjens val när kampanjen är redo. */
  async function quickFetch(s: StreamInfo) {
    if ((!general && !profile?.ready) || running) {
      pick(s.vod_id); // valet eller hindret syns under knappen överst
      return;
    }
    setQuickBusy(s.vod_id);
    setQuickErrors((all) => ({ ...all, [s.vod_id]: "" }));
    try {
      const run = await api.campaign.runs.create({ profile: campaign, vod_id: s.vod_id, game: s.game ?? undefined });
      router.push(`/runs/${run.id}`);
    } catch (err) {
      setQuickErrors((all) => ({ ...all, [s.vod_id]: err instanceof Error ? err.message : "Could not start the project. Try again." }));
      setQuickBusy(null);
    }
  }

  /** En egen video: Egna videor tar över filerna, med valen för kampanjen. */
  function takeFiles(list: FileList | null) {
    const files = videoFiles(list);
    if (files.length === 0) {
      setFileError(`That is not a video. Choose ${VIDEO_TYPES.join(", ")}.`);
      return;
    }
    handOverFiles(files);
    router.push(`/uploads?kampanj=${encodeURIComponent(campaign)}`);
  }

  function switchTo(id: string) {
    setSelectedCampaign(id);
    router.refresh();
  }

  return (
    <>
      <section className="mx-auto max-w-[720px] pt-2 pb-2 text-center">
        <h2 className="text-2xl font-bold tracking-tight">Make clips</h2>
        <p className="mt-1.5 text-muted-foreground">Paste a video link (Twitch, YouTube and more), or drag in your own video. The app does the rest.</p>

        <form
          className="mt-6"
          onSubmit={(e) => {
            e.preventDefault();
            handleStart();
          }}
        >
          <div
            onDragOver={(e) => {
              if (!e.dataTransfer.types.includes("Files")) return;
              e.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => {
              if (!e.dataTransfer.files.length) return;
              e.preventDefault();
              setDragging(false);
              takeFiles(e.dataTransfer.files);
            }}
            className={cn(
              "flex flex-wrap items-center gap-3 rounded-xl border bg-panel px-4.5 py-4 text-left focus-within:border-brand",
              dragging ? "border-2 border-dashed border-brand bg-brand/10" : "border-line"
            )}
          >
            <Link2 className="size-5 shrink-0 text-muted-foreground" aria-hidden />
            <input
              aria-label="Video link or Twitch VOD ID"
              value={link}
              onChange={(e) => setLink(e.target.value)}
              placeholder={dragging ? "Drop the video here" : "https://… video link or Twitch VOD"}
              className="min-w-0 flex-1 basis-40 bg-transparent text-base outline-none placeholder:text-muted-foreground"
              autoFocus
            />
            {vodLoading && <Loader2 className="size-4 animate-spin text-muted-foreground" aria-label="Loading the VOD" />}
            {linkLoading && <Loader2 className="size-4 animate-spin text-muted-foreground" aria-label="Loading the video" />}
            {link ? (
              <button
                type="button"
                onClick={() => setLink("")}
                className="inline-flex items-center gap-1 rounded-md px-1.5 text-sm text-muted-foreground hover:text-foreground"
              >
                <X className="size-3.5" aria-hidden />
                Remove
              </button>
            ) : DEMO ? (
              // Demoläget: ingen server att ladda upp till.
              <span title={DEMO_OFF} className="inline-flex cursor-not-allowed items-center gap-1.5 rounded-lg border border-line px-2.5 py-1.5 text-sm text-muted-foreground opacity-50">
                <Upload className="size-3.5" aria-hidden />
                Own video
              </span>
            ) : (
              <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-line px-2.5 py-1.5 text-sm text-muted-foreground hover:text-foreground focus-within:outline-2 focus-within:outline-brand">
                <Upload className="size-3.5" aria-hidden />
                Own video
                <input
                  type="file"
                  accept={VIDEO_TYPES.join(",")}
                  multiple
                  className="sr-only"
                  onChange={(e) => {
                    takeFiles(e.target.files);
                    e.target.value = "";
                  }}
                />
              </label>
            )}
          </div>

          {fileError && (
            <p role="alert" className="mt-2 text-left text-sm text-bad">
              {fileError}
            </p>
          )}
          {link.trim() && !candidate && !linkUrl && (
            <p className="mt-2 text-left text-sm text-warn">
              That does not look like a video link or a Twitch VOD. Paste a link that starts with https://, like
              https://www.youtube.com/watch?v=… or https://www.twitch.tv/videos/2925991945.
            </p>
          )}
          {candidate && !vodId && (
            <p role="alert" className="mt-2 text-left text-sm text-bad">
              The VOD ID {candidate} has {candidate.length} digits. A VOD ID has 6–15 digits, for example 2925991945.
            </p>
          )}
          {vodError && (
            <p role="alert" className="mt-2 text-left text-sm text-bad">
              {vodError}
            </p>
          )}
          {linkError && (
            <p role="alert" className="mt-2 text-left text-sm text-bad">
              {linkError}
            </p>
          )}

          {video && (
            <div className="mt-3 flex gap-4 rounded-xl border border-line bg-panel p-3 text-left">
              {video.thumbnail_url ? (
                // eslint-disable-next-line @next/next/no-img-element -- Twitch-bild eller videons bild.
                <img src={video.thumbnail_url} alt="" className="aspect-video w-28 shrink-0 rounded-lg object-cover sm:w-40" />
              ) : (
                <div className="aspect-video w-28 shrink-0 rounded-lg bg-[#1f1f26] sm:w-40" />
              )}
              <div className="min-w-0 space-y-1">
                <p className="line-clamp-2 font-semibold leading-snug break-words">{video.title}</p>
                <p className="text-[13px] text-muted-foreground">
                  {vod
                    ? `${vod.channel_name}, ${vod.game ?? "unknown game"}`
                    : linkVideo?.channel_name || linkVideo?.site}
                  , {duration(video.duration_s)}
                </p>
                <p className="text-[13px] text-muted-foreground">
                  About {video.estimate.minutes} min
                  {finishCost(video.estimate.cost_usd, video.estimate.cost, fast)}
                  .{" "}
                  {video.downloaded
                    ? `The ${what} is already on disk.`
                    : `Downloads ${gb.format(video.estimate.download_gb)} GB, ${gb.format(video.estimate.disk_free_gb)} GB free.`}
                </p>
              </div>
            </div>
          )}

          {video && (
            <>
              <div className="mt-3.5 flex flex-wrap justify-center gap-2">
                <Chip label="Campaign:" warn={!fits}>
                  <span className={cn("px-1.5 font-medium", fits ? "text-foreground" : "text-warn")}>
                    {profile?.streamer || campaignLabel(campaign)}
                  </span>
                </Chip>
                <Chip label="Game:">
                  <input
                    value={game}
                    onChange={(e) => setGame(e.target.value)}
                    placeholder="unknown"
                    className={cn(chipField, "w-28 placeholder:text-muted-foreground")}
                  />
                </Chip>
                {profile?.clip_min_s != null && profile.clip_max_s != null && (
                  <Chip label="Length:">
                    <input
                      aria-label="Shortest clip in seconds"
                      inputMode="numeric"
                      value={minS}
                      onChange={(e) => setMinS(e.target.value)}
                      className={cn(chipField, "w-9 text-right tabular-nums")}
                    />
                    –
                    <input
                      aria-label="Longest clip in seconds"
                      inputMode="numeric"
                      value={maxS}
                      onChange={(e) => setMaxS(e.target.value)}
                      className={cn(chipField, "w-9 tabular-nums")}
                    />
                    <span className="pr-1.5">s</span>
                  </Chip>
                )}
                <Chip label={`Part of the ${what}:`}>
                  <input
                    aria-label={`Start in the ${what} (h:mm:ss)`}
                    value={start}
                    onChange={(e) => setStart(e.target.value)}
                    placeholder="0:00:00"
                    className={cn(chipField, "w-[4.5rem] text-right tabular-nums placeholder:text-muted-foreground")}
                  />
                  –
                  <input
                    aria-label={`End in the ${what} (h:mm:ss)`}
                    value={end}
                    onChange={(e) => setEnd(e.target.value)}
                    placeholder={clock(video.duration_s)}
                    className={cn(chipField, "w-[4.5rem] tabular-nums placeholder:text-muted-foreground")}
                  />
                </Chip>
              </div>

              {fast ? (
                <p className="mt-3 text-left text-[13px] text-muted-foreground">
                  The campaign chooses clips with the signals (chat, audio and viewer clips), without Claude.
                </p>
              ) : mode === "sok" ? null : (
                <label className="mt-3 block text-left">
                  <span className="flex justify-between text-[13px] text-muted-foreground">
                    Look for
                    <span className={cn("tabular-nums", focus.length > FOCUS_MAX && "text-bad")}>
                      {focus.length} / {FOCUS_MAX}
                    </span>
                  </span>
                  <textarea
                    value={focus}
                    onChange={(e) => setFocus(e.target.value)}
                    rows={2}
                    placeholder="For example: clutch, rage, funny deaths. Empty means the campaign's usual formats."
                    className="mt-1 w-full resize-y rounded-xl border border-line bg-panel px-3.5 py-2.5 text-sm outline-none placeholder:text-muted-foreground focus:border-brand"
                  />
                </label>
              )}

              <div role="radiogroup" aria-label="What the app does" className="mt-3 grid gap-2 text-left sm:grid-cols-3">
                {([
                  ["klipp", "Make clips for me", "The app picks the moments and makes the clips."],
                  ["ogonblick", "Show me the moments", "The app picks the moments. You choose which ones to clip."],
                  ["sok", "Search for something", "The app finds the moments that match your search. You choose which ones to clip."],
                ] as const).map(([id, label, hint]) => (
                  <label
                    key={id}
                    className={cn(
                      "flex cursor-pointer gap-3 rounded-xl border px-3 py-2.5 text-sm",
                      mode === id ? "border-brand bg-brand/10" : "border-line hover:border-[#3a3a44]"
                    )}
                  >
                    <input type="radio" name="mode" checked={mode === id} onChange={() => setMode(id)} className="mt-0.5 accent-[#7c5cff]" />
                    <span>
                      {label}
                      <span className="block text-xs text-muted-foreground">{hint}</span>
                    </span>
                  </label>
                ))}
              </div>
              {mode === "sok" && <SearchQuery query={query} ideas={ideas} onChange={setQuery} />}
            </>
          )}

          <button
            type="submit"
            disabled={!canStart}
            className="mt-3 flex w-full items-center justify-center gap-2 rounded-[10px] bg-[#fafafa] p-4 text-[17px] font-semibold text-[#111] transition-opacity focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand disabled:cursor-not-allowed disabled:opacity-40"
          >
            {starting && <Loader2 className="size-4 animate-spin" aria-hidden />}
            {starting ? "Starting…" : mode === "sok" ? "Search" : mode === "ogonblick" ? "Find moments" : existing ? "Get more clips" : "Get clips"}
          </button>

          {/* Hindren står direkt under knappen, så att Robin ser varför den är grå. */}
          {video && (blockers.length > 0 || (profile?.problems.length ?? 0) > 0) && (
            <ul className="mt-3 space-y-1.5 text-left text-sm" aria-label="This blocks the start">
              {blockers.map((b) => (
                <li key={b.text} className="flex gap-2 rounded-lg border border-[#4d1d1d] bg-[#1c0f10] px-3 py-2 text-[#fca5a5]">
                  <AlertTriangle className="mt-0.5 size-4 shrink-0 text-bad" aria-hidden />
                  <span>
                    <span className="sr-only">Blocks the start: </span>
                    {b.text}
                    {b.href && (
                      <>
                        {" "}
                        <Link href={b.href} className="font-medium underline underline-offset-4 hover:text-foreground">
                          {b.linkText}
                        </Link>
                      </>
                    )}
                  </span>
                </li>
              ))}
              {/* "Går att köra" stämmer inte när något annat stoppar starten, till exempel en live-stream. */}
              {profile?.ready && profile.problems.length > 0 && blockers.length === 0 && (
                <li className="px-1 pt-1 font-medium text-warn">{readyText(profile)}.</li>
              )}
              {profile?.problems.map((text) => (
                <li key={text} className="flex gap-2 rounded-lg border border-[#5a4416] bg-[#1b160b] px-3 py-2 text-warn">
                  <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden />
                  <span>
                    {text}
                    {/* ProblemFix har också nycklarna, med länk till rätt nyckel i Inställningar. */}
                    <ProblemFix id={profile.name} problem={text} />
                  </span>
                </li>
              ))}
            </ul>
          )}
          {video && !fits && (
            <div role="status" className="mt-3 rounded-lg border border-[#5a4416] bg-[#1b160b] px-3 py-2 text-left text-sm text-warn">
              <p>
                The channel {video.channel_name} is not part of {profile?.streamer || campaign}. The app checks it when you
                press Get clips.
              </p>
              {others.length > 0 && (
                <p className="mt-1.5 flex flex-wrap items-center gap-1.5">
                  Campaigns that fit:
                  {others.map((p) => (
                    <button
                      key={p.name}
                      type="button"
                      onClick={() => switchTo(p.name)}
                      className="rounded-md border border-[#5a4416] px-2 py-0.5 font-medium hover:bg-white/5"
                    >
                      {p.streamer || p.name}
                    </button>
                  ))}
                </p>
              )}
            </div>
          )}
          {vod && !fits && others.length === 0 && (
            <Link
              href={`/campaigns/new?${new URLSearchParams({ channel: vod.channel, streamer: vod.channel_name })}`}
              className="mt-3 inline-flex h-9 items-center gap-1.5 rounded-lg bg-brand px-3 text-sm font-medium text-white focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand"
            >
              Create campaign for {vod.channel_name}
            </Link>
          )}

          {startError && (
            <p role="alert" className="mt-3 rounded-lg border border-[#4d1d1d] bg-[#1c0f10] px-3 py-2 text-left text-sm text-[#fca5a5]">
              {startError}
              <KeyFix problem={startError} />
            </p>
          )}

          {existing && (
            <p className="mt-2 text-left text-sm text-muted-foreground">
              The {thing} already has a project.{" "}
              <Link href={`/runs/${existing.run_id}`} className="font-medium text-foreground underline underline-offset-4">
                Open the project
              </Link>
              . Get more clips makes new clips in the same project.
            </p>
          )}
        </form>

        <nav aria-label="Projects and uploads" className="mt-5 flex flex-wrap justify-center gap-2 text-sm">
          <Link
            href="/projects"
            className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-line px-3 text-muted-foreground hover:text-foreground focus-visible:outline-2 focus-visible:outline-brand"
          >
            <FolderOpen className="size-4" aria-hidden />
            All projects
          </Link>
          <Link
            href="/uploads"
            className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-line px-3 text-muted-foreground hover:text-foreground focus-visible:outline-2 focus-visible:outline-brand"
          >
            <Upload className="size-4" aria-hidden />
            Uploads
          </Link>
        </nav>
      </section>
      {!general && <LiveWatch profile={campaign} />}

      {loadError && (
        <div role="alert" className="mt-8 flex flex-wrap items-center gap-3 rounded-lg border border-[#4d1d1d] bg-[#1c0f10] px-3 py-2 text-sm text-[#fca5a5]">
          <span className="flex-1">{loadError}</span>
          <button
            type="button"
            onClick={load}
            className="inline-flex h-8 items-center rounded-lg border border-[#4d1d1d] px-3 font-medium hover:bg-white/5"
          >
            Try again
          </button>
        </div>
      )}

      {/* Svarar inte servern är det samma fel: då visas bara rutan ovanför. */}
      {streamsError && !loadError ? (
        <p className="mx-auto mt-6 max-w-[720px] text-center text-xs text-muted-foreground">
          Could not load the latest streams from Twitch.{" "}
          <button type="button" onClick={loadStreams} className="font-medium text-foreground underline underline-offset-4">
            Try again
          </button>
        </p>
      ) : (
        streams &&
        streams.length > 0 && (
          <section className="mt-9" aria-label="Latest streams">
            <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
              <h2 className="text-lg font-semibold">Latest streams</h2>
              {scored && (
                <div className="flex overflow-hidden rounded-[9px] border border-line text-[13px]">
                  {(
                    [
                      ["best", "Best to clip"],
                      ["new", "Newest"],
                    ] as const
                  ).map(([id, label]) => (
                    <button
                      key={id}
                      type="button"
                      aria-pressed={streamSort === id}
                      onClick={() => setStreamSort(id)}
                      className="px-3 py-1.5 text-muted-foreground hover:text-foreground aria-pressed:bg-panel aria-pressed:text-foreground"
                    >
                      {label}
                    </button>
                  ))}
                </div>
              )}
            </div>
            <div className="-mx-1 flex snap-x gap-3 overflow-x-auto px-1 pt-1 pb-2">
              {shownStreams?.map((s) => (
                <StreamCard
                  key={s.vod_id}
                  stream={s}
                  selected={s.vod_id === vodId}
                  onPick={pick}
                  onFetch={quickFetch}
                  busy={quickBusy === s.vod_id}
                  error={quickErrors[s.vod_id]}
                />
              ))}
            </div>
            {streams.every((s) => s.viewer_clips === null) && (
              <p className="mt-1 text-xs text-muted-foreground">
                Viewer clips are not counted yet. Add the Twitch keys in{" "}
                <Link href="/settings" className="underline underline-offset-4 hover:text-foreground">
                  Settings
                </Link>
                .
              </p>
            )}
          </section>
        )
      )}

      <LiveChannelCard />
    </>
  );
}

