"use client";

import { type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { CheckCircle2, Clock, RefreshCw, Upload, X } from "lucide-react";
import { Button, buttonVariants } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { ClipResultRow, ignoreKey } from "@/components/ClipResultRow";
import { EditingList } from "@/components/EditingList";
import { PostedList } from "@/components/PostedList";
import { useInstagramStatus } from "@/components/InstagramSend";
import { freePlatforms, type Posting, PublishFor, type PublishRequest } from "@/components/PublishDialog";
import { RemoveFromQueue } from "@/components/RemoveFromQueue";
import { ScheduledList } from "@/components/ScheduledList";
import { type BulkAction, BulkBar } from "@/components/BulkBar";
import { api } from "@/lib/api";
import { overviewApi } from "@/lib/overviewApi";
import { type BulkResult, oneByOne, scheduleQuestion, scheduleResults, submitLinks, submitStep, summary, toggle } from "@/lib/bulk";
import { todayApi } from "@/lib/todayApi";
import { hasCampaign } from "@/lib/campaignName";
import { pollWhileVisible } from "@/lib/poll";
import { newlyPosted } from "@/lib/posted";
import { POSTED, rowsOf, rowStatus } from "@/lib/statistik";
import { nextActive } from "@/lib/review";
import {
  type ClipSort,
  type ClipStep,
  countByStatus,
  defaultStep,
  isStep,
  SORT_LABELS,
  SORTS,
  sortClips,
  STEP_STATUSES,
  stepCount,
  stepOrder,
  submitDeadline,
} from "@/lib/steps";
import { cn, SUMMARY_CHANGED } from "@/lib/utils";
import type {
  CampaignClip,
  CampaignProfile,
  CampaignProfileDetail,
  CampaignStatus,
  CampaignRunInfo,
  Platform,
  ScheduledPost,
  TikTokStatus,
  YouTubeStatus,
} from "@/lib/types";

/** Flikarna: stegen och Posted, som följer postade inlägg (förut sidan Stats). */
type Tab = ClipStep | "postade";

/** Fliken i ?tab om den finns, annars den första med klipp. counts null: listan är inte läst än. */
function pickTab(tabParam: string | undefined, order: ClipStep[], counts: Partial<Record<CampaignStatus, number>> | null): Tab {
  if (tabParam === "postade") return tabParam;
  if (isStep(tabParam) && order.includes(tabParam)) return tabParam;
  return counts ? defaultStep(counts, order) : "granska";
}

const TABS: Record<Tab, { label: string; description: string }> = {
  redigera: {
    label: "Editing",
    description: "Clips you are editing. Open one in the editor, or pick several and apply a template.",
  },
  granska: {
    label: "To review",
    description: "All clips in the campaign waiting for your yes or no. J and K switch clips, Y is yes and N is no.",
  },
  posta: {
    label: "Ready to post",
    description: "Approved clips. Press Publish and choose an account, now or later, draft, direct or post yourself.",
  },
  "skicka-in": {
    label: "Submit",
    description: "Posted clips. Submit the link in Content Rewards within 30 minutes of saving it.",
  },
  postade: {
    label: "Posted",
    description: "Your posted posts: submit, fill in views, send analytics and mark Paid.",
  },
};

// Tangenterna i Att granska, på en rad under flikarna.
const SHORTCUTS: [string, string][] = [
  ["J/K", "next/previous"],
  ["Y", "yes"],
  ["Shift+Y", "yes and publish"],
  ["N", "no"],
  ["Space", "play/pause"],
  ["1–n", "format"],
  ["E", "edit"],
  ["C", "copy caption"],
];

const POLL_MS = 15_000;
const UPLOAD = "upload";
const PENDING = ["waiting", "running"];
const timeText = new Intl.DateTimeFormat("en-US", { timeZone: "Europe/Stockholm", hour: "2-digit", minute: "2-digit", hourCycle: "h23" });

/** Besked efter ett steg, fast längst ner, med länk till nästa steg och Ångra. */
interface Notice {
  text: string;
  href?: string;
  linkText?: string;
  undo?: () => Promise<CampaignClip>;
  /** Publish now: öppna Publicera för klippet direkt efter Ja. */
  publish?: number;
  /** Efter Nej: klippet som orsaksknapparna sparar på. */
  rejectId?: number;
}

// Snabbknapparna efter Nej, plus Other med fritext. Samma lista och längd som REJECT_REASONS i campaign/cliplog.py.
const REJECT_REASONS = ["Slow start", "No payoff", "Too long", "Bad picture", "Needs context"];
const REJECT_NOTE_MAX = 100;

/** Orsaken till Nej. Frivillig: Robin kan gå vidare utan att trycka. Ingen tangent, så att 1–9 fortsätter välja format. */
function RejectReasons({ clipId, onSaved }: { clipId: number; onSaved: (clip: CampaignClip) => void }) {
  const [other, setOther] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save(reason: string) {
    setSaving(true);
    setError(null);
    try {
      onSaved(await api.campaign.clips.patch(clipId, { reject_reason: reason }));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save the reason");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div role="group" aria-label="Why no? Optional" className="w-full">
      <p className="mb-1.5 text-muted-foreground">Why no? Optional, it teaches Claude.</p>
      {other === null ? (
        <div className="flex flex-wrap gap-1.5">
          {REJECT_REASONS.map((reason) => (
            <Button key={reason} size="sm" variant="outline" disabled={saving} onClick={() => save(reason)}>
              {reason}
            </Button>
          ))}
          <Button size="sm" variant="outline" disabled={saving} onClick={() => setOther("")}>
            Other
          </Button>
        </div>
      ) : (
        <form
          className="flex gap-1.5"
          onSubmit={(e) => {
            e.preventDefault();
            save(other.trim() ? `Other: ${other.trim()}` : "Other");
          }}
        >
          <Input
            autoFocus
            className="h-8"
            aria-label="Other reason"
            placeholder="What was wrong?"
            maxLength={REJECT_NOTE_MAX}
            value={other}
            onChange={(e) => setOther(e.target.value)}
          />
          <Button size="sm" type="submit" disabled={saving}>
            Save
          </Button>
        </form>
      )}
      {error && (
        <p role="alert" className="mt-1.5 text-bad">
          {error}
        </p>
      )}
    </div>
  );
}

const back = (clip: CampaignClip, status: CampaignClip["status"]) => () => api.campaign.clips.patch(clip.id, { status });

// Beskedet per stegbyte, som "från>till". Att granska är både renderad och underkand.
const NOTICES: Record<string, (clip: CampaignClip, name: string) => Notice> = {
  "granska>godkand": (clip, name) => ({
    text: `Approved. ${name} is in Ready to post.`,
    href: `/queue?tab=posta#klipp-${clip.id}`,
    linkText: "Open Ready to post",
    undo: back(clip, "renderad"),
    publish: clip.id,
  }),
  "granska>nekad": (clip, name) => ({
    text: `Rejected. ${name} is under Rejected.`,
    undo: back(clip, "renderad"),
    rejectId: clip.reject_reason ? undefined : clip.id,
  }),
  "godkand>postad": (clip) =>
    hasCampaign(clip.profile)
      ? { text: "Posted. Submit the link in Content Rewards within 30 minutes.", href: `/queue?tab=skicka-in#klipp-${clip.id}`, linkText: "Open Submit" }
      : { text: "Posted. Fill in the views under Posted when they come.", href: "/queue?tab=postade", linkText: "Open Posted" },
  "postad>inskickad": () => ({ text: "Submitted. Fill in the views under Posted when they come.", href: "/queue?tab=postade", linkText: "Open Posted" }),
  "nekad>renderad": (clip, name) => ({ text: `${name} is in To review again.`, href: `/queue?tab=granska#klipp-${clip.id}`, linkText: "Show" }),
};

function transition(prev: CampaignClip, next: CampaignClip): string {
  const from = prev.status === "renderad" || prev.status === "underkand" ? "granska" : prev.status;
  // Efter Postad räknas allt utom Godkänd som inskickat: Inskickad, Analytics inskickad eller Betald.
  const sent = prev.status === "postad" && next.status !== "godkand";
  return `${from}>${sent ? "inskickad" : next.status}`;
}

const noticeFor = (prev: CampaignClip, next: CampaignClip): Notice | null =>
  NOTICES[transition(prev, next)]?.(next, next.title || "The clip") ?? null;

/** Servern sparar inlägget själv när en uppladdning blir klar, och då lämnar klippet Ready to post vid nästa läsning
 * av listan, med Publicera om det är öppet. Beskedet om 30 minuter visas därför här, också när Publicera är stängt.
 * Inte vid första läsningen, och inte en gång till vid nästa. */
function usePostedNotice(clips: CampaignClip[] | null, show: (notice: Notice) => void) {
  const seen = useRef<CampaignClip[] | null>(null);
  useEffect(() => {
    const [posted] = newlyPosted(seen.current, clips);
    seen.current = clips;
    const notice = posted && noticeFor(posted.prev, posted.next);
    if (!notice) return;
    show(notice);
    window.dispatchEvent(new Event(SUMMARY_CHANGED)); // siffrorna i menyn
  }, [clips, show]);
}

/** Reglerna för kampanjerna som har klipp att granska, posta eller skicka in. En kampanj som inte går att läsa hoppas över. */
async function profileDetails(clips: CampaignClip[]): Promise<CampaignProfileDetail[]> {
  const names = [...new Set(clips.filter((c) => c.status !== "nekad").map((c) => c.profile))].filter(hasCampaign);
  const list = await Promise.all(names.map((name) => api.campaign.profile.get(name).catch(() => null)));
  return list.filter((d): d is CampaignProfileDetail => d !== null);
}

/** J eller K när fokus inte står i ett fält, annars null. */
function navKey(e: KeyboardEvent): "j" | "k" | null {
  const key = e.key.toLowerCase();
  if (ignoreKey(e)) return null;
  return key === "j" || key === "k" ? key : null;
}

/** profile: den valda kampanjen eller General. Clips visar bara dess klipp. */
export function QueueClient({ tab: tabParam, profile }: { tab?: string; profile: string }) {
  const router = useRouter();
  const pathname = usePathname();
  const [clips, setClips] = useState<CampaignClip[] | null>(null);
  const [profiles, setProfiles] = useState<CampaignProfile[]>([]);
  const [runs, setRuns] = useState<CampaignRunInfo[]>([]);
  const [details, setDetails] = useState<CampaignProfileDetail[]>([]);
  // Uppskattad intäkt per klipp, för Posted. Extra: listan visas ändå.
  const [estimates, setEstimates] = useState<Map<number, number>>(new Map());
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  // null: servern har inget schema (äldre server), då döljs delen.
  const [schedule, setSchedule] = useState<ScheduledPost[] | null>(null);
  const [scheduleDone, setScheduleDone] = useState(false);
  const [youtube, setYoutube] = useState<YouTubeStatus | null>(null);
  const [tiktok, setTiktok] = useState<TikTokStatus | null>(null);
  const [instagram, loadInstagram] = useInstagramStatus();
  // Statusanropet misslyckades. Då är läget okänt, inte att inget konto är kopplat.
  const [tiktokFailed, setTiktokFailed] = useState(false);
  const tiktokRef = useRef(tiktok);
  tiktokRef.current = tiktok;
  // När listan senast lästes, och om senaste läsningen misslyckades.
  const [lastUpdated, setLastUpdated] = useState<number | null>(null);
  const [offline, setOffline] = useState(false);
  // Klippet som har Publicera öppet utan knappen i raden: Publish now och Shift+Y.
  const [publishId, setPublishId] = useState<number | null>(null);
  const [showRejected, setShowRejected] = useState(false);
  // Sorteringen Robin valde, och i vilken lista. Den nollställs när listan byts.
  const [sort, setSort] = useState<{ list: ClipStep | "nekad"; by: ClipSort } | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [undoing, setUndoing] = useState(false);
  const [undoError, setUndoError] = useState<string | null>(null);
  // Ett gammalt fel från Ångra hör inte till det nya beskedet.
  const showPosted = useCallback((posted: Notice) => {
    setUndoError(null);
    setNotice(posted);
  }, []);
  usePostedNotice(clips, showPosted);
  const [request, setRequest] = useState<PublishRequest | null>(null);
  const [activeId, setActiveId] = useState<number | null>(null);
  const [now, setNow] = useState(() => Date.now());
  // Massåtgärder: valda klipp i listan som visas, och resultatet per klipp efter senaste åtgärden.
  const [selected, setSelected] = useState<number[]>([]);
  const [bulkBusy, setBulkBusy] = useState(false);
  const [bulkResult, setBulkResult] = useState<{ text: string; rows: BulkResult[] } | null>(null);

  const loadSchedule = useCallback(() => {
    api.campaign.schedule
      .list()
      .then(setSchedule)
      .catch(() => setSchedule(null))
      .finally(() => setScheduleDone(true));
  }, []);

  // Alla klipp i kampanjen, också postade klipp när kampanjen är avstängd.
  const listClips = useCallback(() => api.campaign.profileClips(profile), [profile]);

  const loadEstimates = useCallback(() => {
    if (!hasCampaign(profile)) return; // General tjänar inget
    overviewApi
      .summary(profile)
      .then((s) => setEstimates(new Map(s.earnings?.per_clip.map((c) => [c.id, c.usd]))))
      .catch(() => {});
  }, [profile]);

  const loadTiktok = useCallback(() => {
    return api.campaign.tiktok
      .status()
      .then((status) => {
        setTiktok(status);
        setTiktokFailed(false);
      })
      .catch(() => {
        setTiktok(null);
        setTiktokFailed(true);
      });
  }, []);

  const load = useCallback(async () => {
    setRefreshing(true);
    try {
      const [clipData, profileData, runData] = await Promise.all([
        listClips(),
        // Formaten och länken till projektet är extra; listan ska visas ändå.
        api.campaign.profiles().catch(() => [] as CampaignProfile[]),
        api.campaign.runs.list().catch(() => [] as CampaignRunInfo[]),
      ]);
      setClips(clipData);
      setProfiles(profileData);
      setRuns(runData);
      setError(null);
      setLastUpdated(Date.now());
      setOffline(false);
      profileDetails(clipData).then(setDetails).catch(() => {});
      loadSchedule();
      loadEstimates();
      // Kontonas namn i schemat och valen i Publicera.
      api.campaign.youtube.status().then(setYoutube).catch(() => setYoutube(null));
      loadInstagram();
      loadTiktok();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load the clips");
      setOffline(true);
    } finally {
      setRefreshing(false);
    }
  }, [listClips, loadSchedule, loadEstimates, loadTiktok, loadInstagram]);

  useEffect(() => {
    load();
  }, [load]);

  // Schemat och klippen ändras av servern (uppladdning vid tiden). Läs om dem tyst medan fliken syns.
  // Bara ett ändrat svar byter state, så att raderna inte ritas om och öppna formulär står kvar.
  useEffect(() => {
    const same = <T,>(next: T) => (prev: T) => (JSON.stringify(prev) === JSON.stringify(next) ? prev : next);
    return pollWhileVisible(() => {
      api.campaign.schedule.list().then((next) => setSchedule(same<ScheduledPost[] | null>(next))).catch(() => {});
      listClips()
        .then((next) => {
          setClips(same<CampaignClip[] | null>(next));
          setLastUpdated(Date.now());
          setOffline(false);
          // Första läsningen av TikTok-kontot misslyckades: fråga igen nu när servern svarar.
          if (!tiktokRef.current) loadTiktok();
        })
        .catch(() => setOffline(true));
    }, POLL_MS);
  }, [listClips, loadTiktok]);

  const counts = useMemo(() => countByStatus(clips ?? []), [clips]);
  // General har ingen Submit: ett postat klipp står under Posted.
  const order = stepOrder(counts).filter((step) => hasCampaign(profile) || step !== "skicka-in");
  const tab = pickTab(tabParam, order, clips ? counts : null);
  const postedCount = rowsOf(clips ?? []).filter((r) => POSTED.includes(rowStatus(r))).length;
  const deadline = submitDeadline(clips ?? [], now);

  // Klockan för Skicka in räknar ner medan något väntar.
  useEffect(() => {
    if (deadline == null) return;
    const timer = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(timer);
  }, [deadline]);

  // Länkar som /queue?tab=posta#klipp-12 rullar till klippet när listan och schemat har kommit.
  // Schemat står ovanför klippen och trycker annars ner klippet efteråt.
  const scrolled = useRef(false);
  useEffect(() => {
    if (!clips || !scheduleDone || scrolled.current) return;
    scrolled.current = true;
    const id = window.location.hash.match(/^#klipp-(\d+)$/)?.[1];
    if (id) document.getElementById(`klipp-${id}`)?.scrollIntoView({ block: "start" });
  }, [clips, scheduleDone]);

  function openTab(step: Tab, clipId?: number) {
    router.replace(`${pathname}?tab=${step}${clipId ? `#klipp-${clipId}` : ""}`, { scroll: !clipId });
    if (clipId) setTimeout(() => document.getElementById(`klipp-${clipId}`)?.scrollIntoView({ block: "start" }), 100);
  }

  function handleUpdate(updated: CampaignClip) {
    const prev = clips?.find((c) => c.id === updated.id);
    setClips((list) => list?.map((c) => (c.id === updated.id ? updated : c)) ?? null);
    if (prev && prev.status !== updated.status) {
      // Ja eller Nej i Att granska: nästa klipp blir aktivt, så att nästa tangent gäller det.
      if (ids.current.includes(updated.id) && !STEP_STATUSES.granska.includes(updated.status)) {
        const next = nextActive(ids.current, updated.id);
        setActiveId(next);
        if (next != null) setTimeout(() => document.getElementById(`klipp-${next}`)?.scrollIntoView({ block: "start", behavior: "smooth" }), 50);
      }
      setUndoError(null);
      setNotice(noticeFor(prev, updated));
      window.dispatchEvent(new Event(SUMMARY_CHANGED)); // siffrorna i menyn
    }
  }

  // Postad eller Ta bort i Att posta: klippet är postat utan länk eller nekat, och finns kvar i klipploggen.
  // Ångra visas fast längst ner.
  function handleRemoved(clip: CampaignClip, cancelled: number) {
    setClips((list) => list?.map((c) => (c.id === clip.id ? clip : c)) ?? null);
    window.dispatchEvent(new Event(SUMMARY_CHANGED));
    setUndoError(null);
    const done = clip.status === "postad_utan_lank" ? "marked as posted" : "removed from Ready to post";
    setNotice({
      text: `${clip.title || "The clip"} is ${done}.${cancelled > 0 ? " The scheduled upload is cancelled and does not start again on Undo." : ""}`,
      undo: () => api.campaign.clips.patch(clip.id, { status: "godkand" }),
    });
    if (cancelled > 0) loadSchedule();
  }

  // Raderat klipp: borta ur klipploggen, så kortet försvinner ur listan. Inget Ångra.
  function handleDeleted(clipId: number) {
    // Det aktiva klippet raderat: nästa blir aktivt, som efter Ja eller Nej, så att nästa tangent gäller rätt klipp.
    if (clipId === activeId) {
      const next = nextActive(ids.current, clipId);
      setActiveId(next);
      if (next != null) setTimeout(() => document.getElementById(`klipp-${next}`)?.scrollIntoView({ block: "start", behavior: "smooth" }), 50);
    }
    setClips((list) => list?.filter((c) => c.id !== clipId) ?? null);
    window.dispatchEvent(new Event(SUMMARY_CHANGED));
    setUndoError(null);
    setNotice({ text: "The clip is deleted." });
  }

  async function undo() {
    if (!notice?.undo) return;
    setUndoing(true);
    try {
      const restored = await notice.undo();
      setClips((list) => list?.map((c) => (c.id === restored.id ? restored : c)) ?? null);
      // Tillbaka i Att granska: klippet blir aktivt igen, så att nästa tangent gäller det.
      if (tab === "granska" && STEP_STATUSES.granska.includes(restored.status)) {
        setActiveId(restored.id);
        setTimeout(() => document.getElementById(`klipp-${restored.id}`)?.scrollIntoView({ block: "start", behavior: "smooth" }), 50);
      }
      window.dispatchEvent(new Event(SUMMARY_CHANGED));
      setNotice(null);
      setUndoError(null);
    } catch (err) {
      setUndoError(err instanceof Error ? err.message : "Could not undo");
    } finally {
      setUndoing(false);
    }
  }

  function runFor(clip: CampaignClip): CampaignRunInfo | undefined {
    // Senaste projektet för samma VOD och kampanj.
    return runs.filter((r) => r.vod_id === clip.vod_id && r.profile === clip.profile).sort((a, b) => b.run_id - a.run_id)[0];
  }
  function sourceFor(clip: CampaignClip) {
    if (clip.vod_id === UPLOAD) return { label: "Own video", href: "/uploads" };
    const run = runFor(clip);
    return run ? { label: run.title || `VOD ${clip.vod_id}`, href: `/runs/${run.run_id}` } : undefined;
  }

  const onChanged = useCallback(() => {
    loadSchedule();
    listClips().then(setClips).catch(() => {});
    window.dispatchEvent(new Event(SUMMARY_CHANGED));
  }, [listClips, loadSchedule]);
  const onRequestDone = useCallback(() => setRequest(null), []);
  const pendingFor = (clip: CampaignClip) => (schedule ?? []).filter((p) => p.clip_id === clip.id && PENDING.includes(p.status));
  const postingFor = (clip: CampaignClip, pending = pendingFor(clip)): Posting => ({
    pending,
    youtube,
    tiktok,
    instagram,
    tiktokFailed,
    onRetryTikTok: loadTiktok,
    campaign: details.find((d) => d.name === clip.profile) ?? null,
    request,
    onRequestDone,
    onChanged,
  });

  function reschedule(post: ScheduledPost) {
    const platform: Platform = post.platform === "youtube" ? "youtube_shorts" : post.platform === "instagram" ? "instagram_reels" : "tiktok";
    const clip = clips?.find((c) => c.id === post.clip_id);
    // Publicera har inget Later för Instagram. Där öppnas Publicera för att skicka nu.
    setRequest({ clipId: post.clip_id, platform, later: post.platform !== "instagram" });
    if (clip) openTab(clip.status === "godkand" ? "posta" : "skicka-in", clip.id);
  }
  const canReschedule = (post: ScheduledPost) =>
    clips?.some((c) => c.id === post.clip_id && ["godkand", "postad"].includes(c.status)) ?? false;

  // Listan som visas sorteras efter Robins val. Utan val, eller efter byte av lista: listans vanliga ordning.
  const list = (step: ClipStep) => (clips ?? []).filter((c) => STEP_STATUSES[step].includes(c.status));
  const rejected = (clips ?? []).filter((c) => c.status === "nekad");
  const shownList = tab === "granska" && showRejected ? "nekad" : tab;
  const sortBy = shownList === "postade" ? "newest" : sort?.list === shownList ? sort.by : SORTS[shownList][0];
  // Alla vägar som byter lista (flikar, Rejected, länkar, schemat) går via shownList.
  useEffect(() => setSort(null), [shownList]);
  // Urvalet och resultatet hör till listan. De töms när fliken byts.
  useEffect(() => {
    setSelected([]);
    setBulkResult(null);
  }, [shownList]);
  // Posted och Editing har egna listor.
  const visible = tab === "postade" || tab === "redigera" ? [] : sortClips(shownList === "nekad" ? rejected : list(tab), sortBy, now);
  // Postade och inskickade klipp som saknar en av kampanjens plattformar. Hopfällda under Att posta.
  const morePlatforms = (clips ?? []).filter((c) => c.status === "inskickad" && freePlatforms(c).length > 0);

  // J och K flyttar mellan klippen i Att granska, rullar dit och markerar raden.
  const ids = useRef<number[]>([]);
  ids.current = tab === "granska" ? visible.map((c) => c.id) : [];
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      const key = navKey(e);
      if (!key || ids.current.length === 0) return;
      e.preventDefault();
      setActiveId((current) => {
        const i = current == null ? -1 : ids.current.indexOf(current);
        const next = key === "j" ? Math.min(i + 1, ids.current.length - 1) : Math.max(i - 1, 0);
        const id = ids.current[next];
        document.getElementById(`klipp-${id}`)?.scrollIntoView({ block: "start", behavior: "smooth" });
        return id;
      });
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // Att granska: första klippet är aktivt när listan har kommit, så att Y fungerar direkt.
  const firstId = ids.current[0];
  const activeShown = activeId != null && ids.current.includes(activeId);
  useEffect(() => {
    if (!activeShown && firstId != null) setActiveId(firstId);
  }, [activeShown, firstId]);

  const publishClip = publishId != null ? clips?.find((c) => c.id === publishId && c.status === "godkand") : undefined;

  const postedDetail = details.find((d) => d.name === profile);
  const postedInfo = postedDetail && { streamer: postedDetail.streamer, analyticsForm: postedDetail.links?.analytics_form ?? null };

  const minutesLeft = deadline != null ? Math.ceil((deadline - now) / 60_000) : null;

  // Ett klipp som redan är schemalagt går inte att schemalägga igen från Ready to post.
  const selectable = tab === "posta" ? visible.filter((c) => pendingFor(c).length === 0) : visible;
  // Bara klipp som syns räknas, så att ett klipp som lämnat listan inte får åtgärden.
  const chosen = selectable.filter((c) => selected.includes(c.id));
  const titleOf = (id: number) => clips?.find((c) => c.id === id)?.title || `Clip ${id}`;
  async function bulk(done: string, act: () => Promise<BulkResult[]>) {
    setBulkBusy(true);
    try {
      const rows = await act();
      setBulkResult({ text: summary(rows, done), rows });
      setSelected(rows.filter((r) => !r.ok).map((r) => r.id)); // de misslyckade står kvar valda
    } catch (err) {
      setBulkResult({ text: err instanceof Error ? err.message : "Something went wrong. Try again.", rows: [] });
    } finally {
      setBulkBusy(false);
      await load();
      window.dispatchEvent(new Event(SUMMARY_CHANGED));
    }
  }
  const chosenIds = () => chosen.map((c) => c.id);
  // Ett anrop per klipp till samma endpoint som knapparna. Godkänn publicerar inget.
  const setStatus = (status: CampaignClip["status"], done: string) => () =>
    bulk(done, () => oneByOne(chosenIds(), (id) => api.campaign.clips.patch(id, { status })));
  // Som knappen Submitted: varje inlägg som väntar, eller klippet när servern inte har inlägg.
  const markSubmitted = () =>
    bulk("submitted", () =>
      oneByOne(chosenIds(), async (id) => {
        const step = submitStep(chosen.find((c) => c.id === id)!);
        if ("skip" in step) throw new Error(step.skip);
        if ("clip" in step) return api.campaign.clips.patch(id, { status: "inskickad" });
        for (const postId of step.posts) await api.campaign.posts.patch(postId, { status: "inskickad" });
      })
    );
  const links = submitLinks(chosen);
  const linkCount = links ? links.split("\n").length : 0;
  async function copyLinks(text: string, n: number) {
    try {
      await navigator.clipboard.writeText(text);
      setBulkResult({ text: `Copied ${n} link${n === 1 ? "" : "s"}, one per line.`, rows: [] });
    } catch {
      setBulkResult({ text: "Could not copy the links. Copy them from each clip.", rows: [] });
    }
  }
  const n = chosen.length;
  const bulkActions: BulkAction[] | null =
    tab === "granska" && !showRejected
      ? [
          { label: `Approve ${n}`, run: setStatus("godkand", "approved"), variant: "default" },
          { label: `Reject ${n}`, run: setStatus("nekad", "rejected") },
        ]
      : tab === "posta" && hasCampaign(profile)
        ? [
            {
              label: `Schedule ${n}`,
              variant: "default",
              run: () => {
                const platforms = details.find((d) => d.name === profile)?.platforms ?? ["youtube_shorts"];
                if (!window.confirm(scheduleQuestion(n, platforms))) return;
                void bulk("scheduled", async () => scheduleResults(chosenIds(), await todayApi.schedule(profile, { clip_ids: chosenIds() })));
              },
            },
          ]
        : tab === "skicka-in"
          ? [
              { label: `Mark ${n} as submitted`, run: markSubmitted, variant: "default" },
              { label: `Copy ${linkCount} link${linkCount === 1 ? "" : "s"}`, run: () => void copyLinks(links, linkCount), disabled: linkCount === 0 },
            ]
          : null;
  const row = (clip: CampaignClip) => {
    const pending = pendingFor(clip);
    return (
      <ClipResultRow
        // Samma rad när servern har sparat, så att videon och öppna fönster står kvar. Raden följer det sparade själv.
        key={clip.id}
        clip={clip}
        formats={profiles.find((p) => p.name === clip.profile)?.formats ?? []}
        runId={runFor(clip)?.run_id}
        source={sourceFor(clip)}
        active={tab === "granska" && clip.id === activeId}
        onUpdate={handleUpdate}
        onReload={load}
        onPublish={(c) => setPublishId(c.id)}
        onDeleted={handleDeleted}
        posting={postingFor(clip, pending)}
        approvedAction={
          clip.status === "godkand" ? (
            <RemoveFromQueue
              clip={clip}
              action="remove"
              pending={pending}
              onRemoved={handleRemoved}
            />
          ) : undefined
        }
        moreAction={
          clip.status === "godkand" ? (
            <RemoveFromQueue
              clip={clip}
              action="posted"
              pending={pending}
              onRemoved={handleRemoved}
            />
          ) : undefined
        }
      />
    );
  };

  const empty = (text: ReactNode) => (
    <div className="mt-4 rounded-2xl border border-dashed border-line px-4 py-8 text-center text-sm text-muted-foreground">{text}</div>
  );
  const linkClass = "text-brand underline-offset-4 hover:underline";

  return (
    <main className="w-full max-w-[1180px] px-4 py-6 pb-28 sm:px-6 md:px-11 md:py-9">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-3xl font-bold tracking-tight">Clips</h1>
          <p className="mt-1.5 text-muted-foreground">Review, post, submit and follow the clips in this campaign.</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {offline && lastUpdated != null && (
            <span role="status" className="text-xs text-warn tabular-nums">
              Last updated {timeText.format(lastUpdated)} · offline
            </span>
          )}
          {/* Egna videor finns inte i menyn. Härifrån når Robin sidan där han lägger in ett eget klipp. */}
          <Link href="/uploads" className={buttonVariants({ variant: "outline" })}>
            <Upload aria-hidden />
            Add own clip
          </Link>
          <Button variant="outline" onClick={load} disabled={refreshing}>
            <RefreshCw className={refreshing ? "animate-spin" : undefined} aria-hidden />
            Refresh
          </Button>
        </div>
      </div>

      <div role="tablist" aria-label="Steps" className="mt-6 flex gap-1 overflow-x-auto border-b border-line [scrollbar-width:none]">
        {[...order, "postade" as const].map((step) => {
          const n = step === "postade" ? postedCount : stepCount(counts, step);
          return (
            <button
              key={step}
              type="button"
              role="tab"
              aria-selected={tab === step}
              onClick={() => {
                setShowRejected(false);
                openTab(step);
              }}
              className={cn(
                "-mb-px flex shrink-0 items-center gap-1.5 border-b-2 px-2.5 py-2.5 text-sm whitespace-nowrap transition-colors sm:gap-2 sm:px-3",
                tab === step ? "border-brand text-foreground" : "border-transparent text-muted-foreground hover:text-foreground"
              )}
            >
              {TABS[step].label}
              <span className={cn("rounded-full px-1.5 text-xs tabular-nums", n > 0 ? "bg-panel text-foreground" : "text-muted-foreground")}>{n}</span>
              {step === "skicka-in" && minutesLeft != null && minutesLeft > 0 && (
                // Smal skärm: klockan står i rutan under flikarna och i menyn, så att alla tre flikar får plats.
                <span className="hidden items-center gap-0.5 text-xs text-violet-200 tabular-nums sm:inline-flex">
                  <Clock className="size-3" aria-hidden />
                  {minutesLeft} min
                </span>
              )}
            </button>
          );
        })}
      </div>
      <p className="mt-3 text-sm text-muted-foreground">{TABS[tab].description}</p>
      {tab === "granska" && !showRejected && (
        <p aria-label="Keyboard shortcuts" className="mt-1.5 hidden flex-wrap gap-x-3 gap-y-1 text-xs text-muted-foreground sm:flex">
          {SHORTCUTS.map(([keys, what]) => (
            <span key={keys}>
              <kbd className="rounded border border-line bg-panel px-1 font-sans text-foreground">{keys}</kbd> {what}
            </span>
          ))}
        </p>
      )}

      {error && (
        <div
          role="alert"
          className="mt-6 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-[#4d1d1d] bg-[#1c0f10] p-4 text-sm text-[#fca5a5]"
        >
          <span>{error}</span>
          <Button size="sm" variant="outline" onClick={load}>
            Try again
          </Button>
        </div>
      )}

      {clips === null && !error && <p className="mt-6 text-sm text-muted-foreground">Loading clips…</p>}

      {clips && tab === "granska" && (
        <div role="group" aria-label="Show" className="mt-4 inline-flex overflow-hidden rounded-lg border border-line text-sm">
          {[false, true].map((rej) => (
            <button
              key={String(rej)}
              type="button"
              aria-pressed={showRejected === rej}
              onClick={() => setShowRejected(rej)}
              className="px-3 py-1.5 text-muted-foreground hover:text-foreground aria-pressed:bg-panel aria-pressed:text-foreground"
            >
              {rej ? `Rejected (${rejected.length})` : `To review (${list("granska").length})`}
            </button>
          ))}
        </div>
      )}

      {clips && tab === "skicka-in" && deadline != null && (
        <p className="mt-4 flex items-center gap-2 rounded-lg border border-violet-500/30 bg-violet-500/10 px-3 py-2 text-sm text-violet-100">
          <Clock className="size-4 shrink-0" aria-hidden />
          The first link must be submitted before {timeText.format(deadline)} ({minutesLeft} min left).
        </p>
      )}

      {clips && tab === "posta" && schedule && schedule.length > 0 && (
        <ScheduledList
          posts={schedule}
          youtube={youtube}
          tiktok={tiktok}
          instagram={instagram}
          onChange={onChanged}
          onReschedule={(post) => (canReschedule(post) ? reschedule(post) : undefined)}
        />
      )}

      {clips && visible.length > 0 && (
        <label className="mt-4 flex items-center gap-2 text-sm text-muted-foreground">
          Sort
          <NativeSelect
            value={sortBy}
            onChange={(e) => shownList !== "postade" && setSort({ list: shownList, by: e.target.value as ClipSort })}
            className="w-48"
          >
            {(shownList === "postade" ? [] : SORTS[shownList]).map((by) => (
              <option key={by} value={by}>
                {SORT_LABELS[by]}
              </option>
            ))}
          </NativeSelect>
        </label>
      )}

      {clips &&
        (visible.length > 0 ? (
          <section aria-label={showRejected ? "Rejected" : TABS[tab].label} className="mt-2">
            {bulkActions && (
              <BulkBar
                selected={n}
                total={selectable.length}
                actions={bulkActions}
                busy={bulkBusy}
                result={bulkResult}
                titleOf={titleOf}
                onSelectAll={() => setSelected(selectable.map((c) => c.id))}
                onClear={() => setSelected([])}
                onCloseResult={() => setBulkResult(null)}
              />
            )}
            {bulkActions
              ? visible.map((clip) => (
                  <div key={clip.id}>
                    {selectable.includes(clip) ? (
                      <label className="mt-3 flex w-fit cursor-pointer items-center gap-1.5 text-xs text-muted-foreground">
                        <input
                          type="checkbox"
                          checked={selected.includes(clip.id)}
                          onChange={() => setSelected((s) => toggle(s, clip.id))}
                          className="size-4 accent-[var(--brand,#7c5cff)]"
                          aria-label={`Select ${clip.title || `clip ${clip.id}`}`}
                        />
                        Select
                      </label>
                    ) : (
                      <p className="mt-3 text-xs text-muted-foreground">Already scheduled</p>
                    )}
                    {row(clip)}
                  </div>
                ))
              : visible.map(row)}
          </section>
        ) : tab === "granska" ? (
          empty(
            showRejected ? (
              "No rejected clips."
            ) : (
              <>
                No clips to review. Get clips from a stream in{" "}
                <Link href="/create" className={linkClass}>
                  Create clips
                </Link>{" "}
                or upload your{" "}
                <Link href="/uploads" className={linkClass}>
                  own video
                </Link>
                .
              </>
            )
          )
        ) : tab === "redigera" ? (
          <EditingList profile={profile} clips={clips} onChanged={load} />
        ) : tab === "postade" ? (
          <PostedList
            clips={clips}
            info={postedInfo}
            estimates={estimates}
            runIdFor={(clip) => runFor(clip)?.run_id}
            now={now}
            onUpdate={(clip) => {
              handleUpdate(clip);
              loadEstimates();
            }}
          />
        ) : tab === "posta" ? (
          empty(
            <>
              Nothing to post right now. Clips you say yes to under{" "}
              <button type="button" className={linkClass} onClick={() => openTab("granska")}>
                To review
              </button>{" "}
              end up here.
            </>
          )
        ) : (
          empty(
            <>
              Nothing to submit. You follow submitted clips under{" "}
              <button type="button" className={linkClass} onClick={() => openTab("postade")}>
                Posted
              </button>
              .
            </>
          )
        ))}

      {clips && tab === "posta" && morePlatforms.length > 0 && (
        <details className="mt-8 rounded-2xl border border-line px-4 py-3">
          <summary className="cursor-pointer text-sm text-muted-foreground hover:text-foreground">
            Submitted clips that can be posted on more platforms ({morePlatforms.length})
          </summary>
          {morePlatforms.map(row)}
        </details>
      )}

      {publishClip && (
        <PublishFor clip={publishClip} posting={postingFor(publishClip)} onUpdate={handleUpdate} onClose={() => setPublishId(null)} />
      )}

      {notice && (
        <div
          role="status"
          // Nere till höger och smal på stor skärm. På mobil överst, så att den inte täcker videons tidslinje.
          className="fixed inset-x-3 bottom-3 z-40 max-sm:top-16 max-sm:bottom-auto flex flex-wrap items-center gap-x-3 gap-y-2 rounded-xl border border-[#174a2a] bg-[#0d1a12] px-4 py-3 text-sm shadow-lg sm:left-auto sm:w-[26rem]"
        >
          <CheckCircle2 className="size-4 shrink-0 text-good" aria-hidden />
          {/* basis-48: på smal skärm hamnar knapparna på en egen rad, i stället för att texten blir en smal spalt. */}
          <span className="min-w-0 grow basis-48 text-good">{notice.text}</span>
          <span className="ml-auto flex shrink-0 items-center gap-2">
            {notice.href && (
              <Link href={notice.href} onClick={() => setNotice(null)} className="font-medium text-foreground underline underline-offset-4">
                {notice.linkText}
              </Link>
            )}
            {notice.publish != null && clips?.some((c) => c.id === notice.publish && c.status === "godkand") && (
              <Button
                size="sm"
                onClick={() => {
                  setPublishId(notice.publish!);
                  setNotice(null);
                }}
              >
                Publish now
              </Button>
            )}
            {notice.undo && (
              <Button size="sm" variant="outline" disabled={undoing} onClick={undo}>
                Undo
              </Button>
            )}
            <Button size="icon-sm" variant="ghost" aria-label="Close" onClick={() => setNotice(null)}>
              <X aria-hidden />
            </Button>
          </span>
          {notice.rejectId != null && (
            <RejectReasons
              key={notice.rejectId}
              clipId={notice.rejectId}
              onSaved={(saved) => {
                setClips((list) => list?.map((c) => (c.id === saved.id ? saved : c)) ?? null);
                setNotice((n) => n && { ...n, text: `Rejected. Reason saved: ${saved.reject_reason}.`, rejectId: undefined });
              }}
            />
          )}
          {undoError && (
            <p role="alert" className="w-full text-bad">
              {undoError}
            </p>
          )}
        </div>
      )}
    </main>
  );
}
