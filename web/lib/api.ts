import type {
  CampaignClip,
  CampaignClipPatch,
  CampaignExamples,
  CampaignLearning,
  ProfileChanges,
  UndoChangeResult,
  CampaignTaste,
  CampaignProfile,
  CampaignProfileCreate,
  CampaignProfileDetail,
  CampaignRunCreate,
  CampaignRunCost,
  CampaignRunDetail,
  CampaignProject,
  CampaignRunInfo,
  CampaignStatus,
  CaptionWord,
  ClipAccounts,
  FormatChoice,
  FormatStats,
  ClipVariant,
  VersionCreate,
  UploadOptions,
  VersionOptions,
  CampaignSummary,
  KeyGroup,
  SetupCheck,
  KeyTest,
  ClipEditInfo,
  ClipPostPatch,
  ClipTranscript,
  Platform,
  Preferences,
  TranscriptionSetting,
  ClipLayoutMode,
  Rect,
  ReframeInfo,
  Run,
  ScheduleCreate,
  ScheduledPost,
  OrganizerExperience,
  ScoutStatus,
  StreamInfo,
  TikTokCreatorInfo,
  TikTokSendBody,
  TikTokStatus,
  TikTokUpload,
  VodInfo,
  YouTubeSendBody,
  YouTubeText,
  YouTubeStatus,
  YouTubeUpload,
} from "./types";
// Kampanjen som nav (kontrakt-chatt.md).
import type { CampaignChat, ChatSummary, MaterialItem, OtherWinner } from "./types";
// Vinnar-läget (ny fas 4).
import type { FastWinner } from "./types";
// Ställ in och konton (flode-kampanjer).
import type { CampaignSettingsBody, ConnectedAccounts } from "./types";
// Ta bort VOD-filen på ett projekt (projekt-ta-bort).
import type { FreedSpace } from "./types";
// Instagram Reels som tredje plattform.
import type { InstagramLimit, InstagramSendBody, InstagramStatus, InstagramUpload } from "./types";
// Videolänk var som helst (valfri-lank).
import type { LinkInfo } from "./types";
// Kampanjsessionerna och deras kostnadsram.
import type { CampaignSession } from "./types";
// Editorn (fas 3).
import type { BackgroundFile, EditingItem, EditTemplate, EffectsLevel, MediaFile, MusicLibrary, MusicTrackInfo, PresetList, Recipe, RecipeResponse } from "./recipe";
// Ögonblickslistan (fas 1).
import type { Moment, RunMoments } from "./types";
// Sökningen och genren (fas 2).
import type { Genre, GenreStatus, MomentSearch } from "./types";
import type { Timeline } from "./timeline";
// Demoläget (NEXT_PUBLIC_DEMO=1): påhittad data ur lib/demo i stället för API:t. Växlas bara här och i de andra fetch-hjälparna.
import { DEMO, DEMO_OFF, demoFetch, picture } from "./demo";

// JSON API calls go through the Next.js rewrite proxy (/api/* → FastAPI).
// This avoids CORS and removes the need for NEXT_PUBLIC_API_BASE in the browser.
// In the demo mode the server's paths (video_url, overlay.url and so on) point at files in public/, served from the root.
const PROXY = DEMO ? "" : "/api";

// Inloggningen på TikTok öppnas direkt mot servern, inte via proxyn: TikTok leder tillbaka till :8000.
const DIRECT = process.env.NEXT_PUBLIC_API_BASE ?? "http://127.0.0.1:8000";

const FIELD_LABEL: Record<string, string> = {
  views: "views",
  likes: "likes",
  comments: "comments",
  shares: "shares",
  url: "the link",
  platform: "platform",
  caption: "the caption",
  title: "the title",
};

// shortcut: läst en gång per sidladdning och delad av alla klipprader; en ändring i en annan flik syns först efter omladdning.
let preferences: Promise<Preferences> | null = null;

async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  if (DEMO) return demoFetch<T>(path, init); // proxyn och servern används aldrig i demoläget
  const res = await fetch(`${PROXY}${path}`, {
    ...init,
    headers: {
      // FormData: webbläsaren sätter typen med gränsen mellan delarna själv.
      ...(init.body instanceof FormData ? {} : { "Content-Type": "application/json" }),
      ...init.headers,
    },
  });
  if (!res.ok) {
    const text = await res.text().catch(() => res.statusText);
    // Servern skriver felet för användaren i detail (svensk text i kampanjlagret).
    let detail: unknown;
    try {
      detail = JSON.parse(text).detail;
    } catch {
      detail = undefined;
    }
    if (res.status === 503 && detail === "Backend unavailable") {
      throw new Error("The app server is not running. Start it and press Try again.");
    }
    if (typeof detail === "string") throw Object.assign(new Error(detail), { status: res.status });
    // FastAPI:s valideringsfel (422) har detail som en lista med fält och meddelande.
    if (Array.isArray(detail)) {
      const fields = detail.map((d) => d?.loc?.at?.(-1)).filter(Boolean).map((f) => FIELD_LABEL[f] ?? f);
      throw new Error(
        `The server did not accept the value${fields.length ? ` in ${fields.join(", ")}` : ""}. Check the fields and try again.`
      );
    }
    throw new Error(`The server answered with error ${res.status}. Try again.`);
  }
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

export const api = {
  runs: {
    // clipsmiths körning; projektsidan läser updated_at för att se när klippen gjorts klara igen.
    get: (id: number) => apiFetch<Run>(`/runs/${id}`),
  },
  campaign: {
    sessions: () => apiFetch<{ sessions: CampaignSession[] }>("/campaign/sessions"),
    /** Godkänn den föreslagna kostnadsramen. 409 när sessionen har ändrat förslaget eller är stängd. */
    approveBudget: (sessionId: number, usd: number) =>
      apiFetch<CampaignSession>(`/campaign/sessions/${sessionId}/budget`, { method: "POST", body: JSON.stringify({ usd }) }),
    /** Ny fas 4: egna inlägg som gick minst dubbelt så fort som kampanjens median, nyast först. Utan profile: alla. */
    fastWinners: (profile?: string) =>
      apiFetch<FastWinner[]>(`/campaign/fast-winners${profile ? `?profile=${encodeURIComponent(profile)}` : ""}`),
    profiles: () => apiFetch<CampaignProfile[]>("/campaign/profiles"),
    profile: {
      get: (id: string) => apiFetch<CampaignProfileDetail>(`/campaign/profiles/${id}`),
      create: (body: CampaignProfileCreate) =>
        apiFetch<CampaignProfileDetail>("/campaign/profiles", { method: "POST", body: JSON.stringify(body) }),
      // Själva PNG-filen som body, inget multipart.
      uploadOverlay: (id: string, file: Blob) =>
        apiFetch<CampaignProfileDetail>(`/campaign/profiles/${id}/overlay`, {
          method: "PUT",
          body: file,
          headers: { "Content-Type": "image/png" },
        }),
      setActive: (id: string, active: boolean) =>
        apiFetch<CampaignProfileDetail>(`/campaign/profiles/${id}/active`, {
          method: "PUT",
          body: JSON.stringify({ active }),
        }),
      yaml: (id: string) => apiFetch<{ yaml: string }>(`/campaign/profiles/${id}/yaml`),
      saveYaml: (id: string, yaml: string) =>
        apiFetch<CampaignProfileDetail>(`/campaign/profiles/${id}/yaml`, {
          method: "PUT",
          body: JSON.stringify({ yaml }),
        }),
      examples: (id: string) => apiFetch<CampaignExamples>(`/campaign/profiles/${id}/examples`),
      // Smaken från virala klipp: alla vägar svarar med smaken och klippen.
      taste: (id: string) => apiFetch<CampaignTaste>(`/campaign/profiles/${id}/taste`),
      collectViral: (id: string) => apiFetch<CampaignTaste>(`/campaign/profiles/${id}/viral/collect`, { method: "POST" }),
      /** genre "" är ingen genre. Utan genre (null) gäller kampanjens. */
      addViralLink: (id: string, url: string, views?: number, genre?: Genre | "" | null) =>
        apiFetch<CampaignTaste>(`/campaign/profiles/${id}/viral/link`, {
          method: "POST",
          body: JSON.stringify({ url, views: views ?? null, genre: genre ?? null }),
        }),
      /** Haikus förslag på genre för en länk. Kampanjens genre om AI:n inte svarar. */
      suggestGenre: (id: string, url: string) =>
        apiFetch<{ genre: Genre | null; reason: string }>(`/campaign/profiles/${id}/viral/link/genre`, {
          method: "POST",
          body: JSON.stringify({ url }),
        }),
      /** Förslag på sökningar, högst 8, utan AI. */
      searchIdeas: (id: string, game?: string | null) =>
        apiFetch<{ ideas: string[] }>(`/campaign/profiles/${id}/search-ideas${game ? `?game=${encodeURIComponent(game)}` : ""}`),
      learning: (id: string) => apiFetch<CampaignLearning>(`/campaign/profiles/${id}/learning`),
      /** 202: toppklippet återskapas i bakgrunden. */
      recreate: (id: string, url: string) =>
        apiFetch<{ started: boolean }>(`/campaign/profiles/${id}/viral/recreate`, { method: "POST", body: JSON.stringify({ url }) }),
      /** Andra kampanjers toppklipp, utan kampanjens egna. */
      winners: (id: string) => apiFetch<OtherWinner[]>(`/campaign/profiles/${id}/winners`),
      // Inställningar som appen själv ändrade, och Ångra för en av dem.
      changes: (id: string) => apiFetch<ProfileChanges>(`/campaign/profiles/${id}/changes`),
      undoChange: (id: string, changeId: number) =>
        apiFetch<UndoChangeResult>(`/campaign/profiles/${id}/changes/${changeId}/undo`, { method: "POST" }),
      analyseTaste: (id: string) => apiFetch<CampaignTaste>(`/campaign/profiles/${id}/taste/analyse`, { method: "POST" }),
      // Efterlikna i ett viralt format: formaten att välja bland, och starten av bakgrundsjobbet.
      formats: (id: string) => apiFetch<FormatChoice[]>(`/campaign/profiles/${id}/formats`),
      efterlikna: (id: string, body: { vod_id: string; format: string; max: number; game: string | null }) =>
        apiFetch<CampaignTaste>(`/campaign/profiles/${id}/efterlikna`, { method: "POST", body: JSON.stringify(body) }),
      reframe: (id: string) => apiFetch<ReframeInfo>(`/campaign/profiles/${id}/reframe`),
      saveReframe: (id: string, body: { webcam_rects: Rect[]; gameplay_rect: Rect; split_ratio: number }) =>
        apiFetch<ReframeInfo>(`/campaign/profiles/${id}/reframe`, { method: "PUT", body: JSON.stringify(body) }),
      /** Bildläget för nya klipp. Rutorna står kvar i filen. */
      saveClipLayout: (id: string, mode: ClipLayoutMode) =>
        apiFetch<ReframeInfo>(`/campaign/profiles/${id}/clip-layout`, { method: "PUT", body: JSON.stringify({ mode }) }),
      frameUrl: (id: string, vodId?: string) =>
        DEMO ? picture(0, "Sample frame") : `${PROXY}/campaign/profiles/${id}/frame${vodId ? `?vod_id=${vodId}` : ""}`,
    },
    vod: (vodId: string) => apiFetch<VodInfo>(`/campaign/vod/${vodId}`),
    /** Genrens grund: mätta klipp och reglerna. 404 för en okänd genre. */
    genre: (genre: Genre) => apiFetch<GenreStatus>(`/campaign/genres/${genre}`),
    // En video från en länk var som helst. 400 med texten när länken inte är en video, 502 när sidan inte svarar.
    link: (url: string) => apiFetch<LinkInfo>(`/campaign/link?url=${encodeURIComponent(url)}`),
    streams: () => apiFetch<StreamInfo[]>("/campaign/streams"),
    // Kampanjens projekt för egna filer och uppladdningar, senaste först.
    projects: {
      list: () => apiFetch<CampaignProject[]>("/campaign/projects"),
      get: (id: number) => apiFetch<CampaignProject>(`/campaign/projects/${id}`),
    },
    runs: {
      list: () => apiFetch<CampaignRunInfo[]>("/campaign/runs"),
      get: (runId: number) => apiFetch<CampaignRunDetail>(`/campaign/runs/${runId}`),
      cost: (runId: number) => apiFetch<CampaignRunCost>(`/campaign/runs/${runId}/cost`),
      create: (body: CampaignRunCreate) =>
        apiFetch<{ id: number }>("/campaign/runs", { method: "POST", body: JSON.stringify(body) }),
      /** Ny körning med samma val. 201 med det nya id:t, 400 om körningen inte misslyckades, 429 om en körning pågår. */
      retry: (runId: number) =>
        apiFetch<{ id: number }>(`/campaign/runs/${runId}/retry`, { method: "POST" }),
      finish: (runId: number) =>
        apiFetch<{ started: boolean }>(`/campaign/runs/${runId}/finish`, { method: "POST" }),
      /** Korta poängklipp med montage i bakgrunden. 202, 409 när en körning pågår. */
      shortClips: (runId: number) =>
        apiFetch<{ started: boolean }>(`/campaign/runs/${runId}/short-clips`, { method: "POST" }),
      /** Signalerna i VOD:en och AI:ns val. 404 med text när kandidaterna inte är sparade än. */
      timeline: (runId: number) => apiFetch<Timeline>(`/campaign/runs/${runId}/timeline`),
      moments: (runId: number) => apiFetch<RunMoments>(`/campaign/runs/${runId}/moments`),
      /** Sök i en färdig körning. 404 utan körning, 409 utan transkript, 422 för en tom eller för lång fråga. */
      searchMoments: (runId: number, query: string) =>
        apiFetch<MomentSearch>(`/campaign/runs/${runId}/moments/search`, { method: "POST", body: JSON.stringify({ query }) }),
      /**
       * Klipper de valda ögonblicken i en ny körning. 202 med den nya körningen, 400 eller 409 med text.
       * edit: klippen flyttas till Editing när de är klippta. templateId: mallen läggs på efter klippningen.
       */
      clipMoments: (runId: number, momentIds: number[], opts: { edit?: boolean; templateId?: string | null } = {}) =>
        apiFetch<{ run_id: number }>(`/campaign/runs/${runId}/moments/clip`, {
          method: "POST",
          body: JSON.stringify({ moment_ids: momentIds, ...(opts.edit && { edit: true, template_id: opts.templateId ?? null }) }),
        }),
      /** Eget ögonblick (källa "manuell"). 201 med ögonblicket, 400 eller 404 med text. */
      addMoment: (runId: number, body: { start_s: number; end_s: number; title?: string }) =>
        apiFetch<Moment>(`/campaign/runs/${runId}/moments`, { method: "POST", body: JSON.stringify(body) }),
    },
    moments: {
      /** Avfärda ("avfardad") eller ångra ("ny"). 400 för valda och klippta. */
      update: (id: number, status: "ny" | "avfardad") =>
        apiFetch<Moment>(`/campaign/moments/${id}`, { method: "PATCH", body: JSON.stringify({ status }) }),
    },
    // Inlägg per plattform. Svaret är hela klippet med alla dess inlägg.
    posts: {
      add: (clipId: number, body: { platform: Platform; url: string }) =>
        apiFetch<CampaignClip>(`/campaign/clips/${clipId}/posts`, { method: "POST", body: JSON.stringify(body) }),
      patch: (postId: number, body: ClipPostPatch) =>
        apiFetch<CampaignClip>(`/campaign/posts/${postId}`, { method: "PATCH", body: JSON.stringify(body) }),
      remove: (postId: number) => apiFetch<CampaignClip>(`/campaign/posts/${postId}`, { method: "DELETE" }),
    },
    /** En egen video görs om och blir ett klipp att granska. 201 med klippet, 400 med svensk text. */
    upload: (form: FormData) => apiFetch<CampaignClip>("/campaign/uploads", { method: "POST", body: form }),
    /** Font, overlay, klistermärke och bildläge för egna videor i kampanjen. */
    uploadOptions: (profile: string) =>
      apiFetch<UploadOptions>(`/campaign/uploads/options?profile=${encodeURIComponent(profile)}`),
    clips: {
      /** posted_off: också postade klipp från avstängda kampanjer, för Statistik. */
      list: (
        filter: { status?: CampaignStatus; vod_id?: string; run_id?: number; project_id?: number; posted_off?: boolean } = {}
      ) => {
        const query = new URLSearchParams(
          Object.entries(filter).map(([key, value]) => [key, String(value)])
        ).toString();
        return apiFetch<CampaignClip[]>(`/campaign/clips${query ? `?${query}` : ""}`);
      },
      patch: (id: number, body: CampaignClipPatch) =>
        apiFetch<CampaignClip>(`/campaign/clips/${id}`, {
          method: "PATCH",
          body: JSON.stringify(body),
        }),
      transcript: (id: number) => apiFetch<ClipTranscript>(`/campaign/clips/${id}/transcript`),
      tiktok: (id: number) => apiFetch<TikTokUpload | null>(`/campaign/clips/${id}/tiktok`),
      youtube: (id: number) => apiFetch<YouTubeUpload | null>(`/campaign/clips/${id}/youtube`),
      youtubeText: (id: number) => apiFetch<YouTubeText>(`/campaign/clips/${id}/youtube/text`),
      sendToYouTube: (id: number, body: YouTubeSendBody) =>
        apiFetch<YouTubeUpload>(`/campaign/clips/${id}/youtube`, { method: "POST", body: JSON.stringify(body) }),
      instagram: (id: number) => apiFetch<InstagramUpload | null>(`/campaign/clips/${id}/instagram`),
      /** 202 med status processing. Servern publicerar när Instagram har behandlat videon. Fel 400, 409, 429 eller 502 med engelsk text. */
      sendToInstagram: (id: number, body: InstagramSendBody) =>
        apiFetch<InstagramUpload>(`/campaign/clips/${id}/instagram`, { method: "POST", body: JSON.stringify(body) }),
      /** 201 med posten, 400 med svensk text, 409 om plattformen redan har en väntande post. */
      schedule: (id: number, body: ScheduleCreate) =>
        apiFetch<ScheduledPost>(`/campaign/clips/${id}/schedule`, { method: "POST", body: JSON.stringify(body) }),
      accounts: (id: number, platform: "tiktok" | "youtube") =>
        apiFetch<ClipAccounts>(`/campaign/clips/${id}/accounts?platform=${platform}`),
      // Claude skriver texten; budgeten gäller. 400 med svensk text vid saknad nyckel eller nådd budget.
      variant: (id: number, body: { platform: "tiktok" | "youtube"; account: string }) =>
        apiFetch<ClipVariant>(`/campaign/clips/${id}/variant`, { method: "POST", body: JSON.stringify(body) }),
      /** Servern kräver kontot: valen och förvalen gäller kontot. */
      versionOptions: (id: number, platform: "tiktok" | "youtube", account: string) =>
        apiFetch<VersionOptions>(`/campaign/clips/${id}/versions/options?platform=${platform}&account=${encodeURIComponent(account)}`),
      /** 201 med den nya versionen som ett eget klipp. Servern renderar först, så det kan ta en minut. */
      createVersion: (id: number, body: VersionCreate) =>
        apiFetch<CampaignClip>(`/campaign/clips/${id}/versions`, { method: "POST", body: JSON.stringify(body) }),
      /** Claude föreslår en ny hook för versionen (kostar lite budget). warning: hooken kanske inte öppnar en fråga. Fel 400/502 med svensk text. */
      suggestVersionHook: (id: number) =>
        apiFetch<{ hook: string; warning?: string }>(`/campaign/clips/${id}/versions/hook`, { method: "POST" }),
      /** 202: 1-3 varianter görs i bakgrunden och hamnar i To review. */
      variants: (id: number, n: number) =>
        apiFetch<{ started: boolean; n: number }>(`/campaign/clips/${id}/variants`, { method: "POST", body: JSON.stringify({ n }) }),
      edit: (id: number) => apiFetch<ClipEditInfo>(`/campaign/clips/${id}/edit`),
      /** headline utelämnad: oförändrad. "": ingen egen text, titeln står i bilden. */
      saveEdit: (id: number, body: { in_s?: number; out_s?: number; title?: string; headline?: string; words?: CaptionWord[] }) =>
        apiFetch<CampaignClip>(`/campaign/clips/${id}/edit`, { method: "POST", body: JSON.stringify(body) }),
      // Utan open_id väljer servern det enda kopplade kontot, och utan mode blir det ett utkast.
      sendToTikTok: (id: number, body?: TikTokSendBody) =>
        apiFetch<TikTokUpload>(`/campaign/clips/${id}/tiktok`, {
          method: "POST",
          body: body ? JSON.stringify(body) : undefined,
        }),
    },
    youtube: {
      status: () => apiFetch<YouTubeStatus>("/campaign/youtube/status"),
      disconnect: (channelId: string) =>
        apiFetch<unknown>(`/campaign/youtube/accounts/${encodeURIComponent(channelId)}/disconnect`, { method: "POST" }),
      // Direkt mot servern som TikTok: Google leder tillbaka till :8000.
      connectUrl: DEMO ? "#" : `${DIRECT}/campaign/youtube/connect`,
    },
    instagram: {
      status: () => apiFetch<InstagramStatus>("/campaign/instagram/status"),
      disconnect: (igUserId: string) =>
        apiFetch<InstagramStatus>(`/campaign/instagram/accounts/${encodeURIComponent(igUserId)}/disconnect`, { method: "POST" }),
      limit: (igUserId: string) =>
        apiFetch<InstagramLimit>(`/campaign/instagram/accounts/${encodeURIComponent(igUserId)}/limit`),
      // Direkt mot servern som YouTube: Meta leder tillbaka till :8000.
      connectUrl: DEMO ? "#" : `${DIRECT}/campaign/instagram/connect`,
    },
    tiktok: {
      status: () => apiFetch<TikTokStatus>("/campaign/tiktok/status"),
      disconnect: () => apiFetch<{ connected: false }>("/campaign/tiktok/disconnect", { method: "POST" }),
      creatorInfo: (openId: string) =>
        apiFetch<TikTokCreatorInfo>(`/campaign/tiktok/accounts/${encodeURIComponent(openId)}/creator_info`),
      disconnectAccount: (openId: string) =>
        apiFetch<unknown>(`/campaign/tiktok/accounts/${encodeURIComponent(openId)}/disconnect`, { method: "POST" }),
      connectUrl: DEMO ? "#" : `${DIRECT}/campaign/tiktok/connect`,
    },
    schedule: {
      list: () => apiFetch<ScheduledPost[]>("/campaign/schedule"),
      // Bara väntande poster kan avbrytas, annars 409.
      cancel: (id: number) => apiFetch<unknown>(`/campaign/schedule/${id}`, { method: "DELETE" }),
    },
    preferences: {
      get: () =>
        (preferences ??= apiFetch<Preferences>("/campaign/preferences").catch((err) => {
          preferences = null; // försök igen nästa gång
          throw err;
        })),
      save: (body: Preferences) =>
        apiFetch<Preferences>("/campaign/preferences", { method: "PUT", body: JSON.stringify(body) }).then((saved) => {
          preferences = Promise.resolve(saved);
          return saved;
        }),
    },
    summary: () => apiFetch<CampaignSummary>("/campaign/summary"),
    /** Siffrorna per viralt format. profile: bara den kampanjens klipp. */
    viralFormats: (profile?: string) =>
      apiFetch<FormatStats[]>(`/campaign/viral-formats${profile ? `?profile=${encodeURIComponent(profile)}` : ""}`),
    scout: {
      status: () => apiFetch<ScoutStatus>("/campaign/scout"),
      refresh: () => apiFetch<unknown>("/campaign/scout/refresh", { method: "POST" }),
      // ref är "märke/serie"; snedstrecket ska stå kvar i sökvägen.
      setDismissed: (ref: string, dismissed: boolean) =>
        apiFetch<unknown>(`/campaign/scout/${ref.split("/").map(encodeURIComponent).join("/")}/${dismissed ? "dismiss" : "undismiss"}`, {
          method: "POST",
        }),
      /** Robins egna poäng för kreatören, 0–20. null tar bort rättelsen. Servern räknar om betygen. */
      setCreator: (login: string, points: number | null) =>
        apiFetch<{ login: string; points: number | null }>(`/campaign/scout/creator/${encodeURIComponent(login)}`, {
          method: "PUT",
          body: JSON.stringify({ points }),
        }),
      /** Avstängd och antal nekade hos arrangören. Det som saknas ändras inte. */
      setOrganizer: (brand: string, body: { banned?: boolean; rejected?: number }) =>
        apiFetch<OrganizerExperience>(`/campaign/scout/organizer/${encodeURIComponent(brand)}`, {
          method: "PUT",
          body: JSON.stringify(body),
        }),
    },
    setup: () => apiFetch<{ checks: SetupCheck[] }>("/campaign/setup"),
    transcription: {
      get: () => apiFetch<TranscriptionSetting>("/campaign/transcription"),
      save: (body: Partial<Pick<TranscriptionSetting, "engine" | "model">>) =>
        apiFetch<TranscriptionSetting>("/campaign/transcription", { method: "PUT", body: JSON.stringify(body) }),
    },
    keys: {
      list: () => apiFetch<{ groups: KeyGroup[] }>("/campaign/keys"),
      // Värdena skickas bara i den här kroppen och sparas inte i webbläsaren.
      save: (values: Record<string, string>) =>
        apiFetch<{ groups: KeyGroup[]; test: KeyTest | null }>("/campaign/keys", { method: "PUT", body: JSON.stringify({ values }) }),
      testTwitch: () => apiFetch<KeyTest>("/campaign/keys/test/twitch", { method: "POST" }),
    },
    /** En sökväg från servern (till exempel overlay.url) via proxyn. */
    proxied: (path: string) => `${PROXY}${path}`,
    videoUrl: (clip: CampaignClip) => `${PROXY}${clip.video_url}`,
    posterUrl: (clip: CampaignClip) => (clip.poster_url ? `${PROXY}${clip.poster_url}` : undefined),
    // video_url kan redan ha en fråga (?v=… efter en redigering).
    downloadUrl: (clip: CampaignClip) => `${PROXY}${clip.video_url}${clip.video_url.includes("?") ? "&" : "?"}download=1`,
    // --- Kampanjen som nav (kontrakt-chatt.md): material, kampanjens klipp och chatten. ---
    material: (id: string) => apiFetch<MaterialItem[]>(`/campaign/profiles/${id}/material`),
    /** Källans video med Range-stöd, för att spela en träff. */
    materialVideoUrl: (vodId: string) => DEMO ? "/demo/clip.mp4" : `${PROXY}/campaign/material/${encodeURIComponent(vodId)}/video`,
    profileClips: (id: string) => apiFetch<CampaignClip[]>(`/campaign/clips?profile=${encodeURIComponent(id)}`),
    chats: {
      list: (id: string) => apiFetch<ChatSummary[]>(`/campaign/profiles/${id}/chats`),
      /** 201 med hela chatten. 402 när budgeten är slut, 409 medan en körning eller sökning pågår. */
      /** recipeId: receptet ur Receptboken som förebild för sökningen. */
      create: (id: string, message: string, modelUrl?: string, recipeId?: number) =>
        apiFetch<CampaignChat>(`/campaign/profiles/${id}/chats`, {
          method: "POST",
          body: JSON.stringify({ message, ...(modelUrl && { model_url: modelUrl }), ...(recipeId != null && { recipe_id: recipeId }) }),
        }),
      get: (chatId: number) => apiFetch<CampaignChat>(`/campaign/chats/${chatId}`),
      send: (chatId: number, body: { message: string } | { confirm: true }) =>
        apiFetch<CampaignChat>(`/campaign/chats/${chatId}/messages`, { method: "POST", body: JSON.stringify(body) }),
      /** 202: klippen görs i bakgrunden, en körning per video. run_ids saknas hos äldre servrar. */
      makeClips: (chatId: number, hitIds: number[]) =>
        apiFetch<{ run_id: number; run_ids?: number[] }>(`/campaign/chats/${chatId}/clips`, { method: "POST", body: JSON.stringify({ hit_ids: hitIds }) }),
    },
    // --- Ställ in och konton (flode-kampanjer). ---
    /** Formuläret Ställ in. Fält som inte skickas rörs inte, och resten av profilen står kvar. */
    saveSettings: (id: string, body: CampaignSettingsBody) =>
      apiFetch<CampaignProfileDetail>(`/campaign/profiles/${id}/settings`, { method: "PUT", body: JSON.stringify(body) }),
    /** Ta bort overlay-bilden. Filens namn står kvar i profilen. */
    deleteOverlay: (id: string) => apiFetch<CampaignProfileDetail>(`/campaign/profiles/${id}/overlay`, { method: "DELETE" }),
    /** Kopplade TikTok-konton och YouTube-kanaler, med kampanjerna som har valt dem. */
    accounts: () => apiFetch<ConnectedAccounts>("/campaign/accounts"),
    /** Ny kampanj. warning: till exempel att Twitch inte svarade, men kampanjen sparades. */
    createProfile: (body: CampaignProfileCreate) =>
      apiFetch<CampaignProfileDetail & { warning?: string | null }>("/campaign/profiles", { method: "POST", body: JSON.stringify(body) }),
  },
};

// --- Hem, Projekt och Egna videor (flode-hem) ---

/** Avbryt ett projekt som hämtar klipp. 202, eller 409 när inget pågår. */
export const cancelRun = (runId: number) =>
  apiFetch<{ cancelling: boolean }>(`/campaign/runs/${runId}/cancel`, { method: "POST" });

/** Samma som api.campaign.upload, men med förloppet för uppladdningen i procent (fetch kan inte visa det). */
export function uploadWithProgress(form: FormData, onProgress: (percent: number) => void): Promise<CampaignClip> {
  if (DEMO) return Promise.reject(new Error(DEMO_OFF));
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${PROXY}/campaign/uploads`);
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(Math.round((e.loaded / e.total) * 100));
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) return resolve(JSON.parse(xhr.responseText) as CampaignClip);
      let detail: unknown;
      try {
        detail = JSON.parse(xhr.responseText).detail;
      } catch {
        detail = undefined;
      }
      if (xhr.status === 503 && detail === "Backend unavailable") return reject(new Error("The app server is not responding."));
      reject(new Error(typeof detail === "string" ? detail : `The server answered with error ${xhr.status}. Try again.`));
    };
    xhr.onerror = () => reject(new Error("The app server is not responding."));
    xhr.send(form);
  });
}

// --- Ta bort VOD-filen på ett projekt (projekt-ta-bort) ---

/** Ta bort projektets VOD-fil och delar. Klippen och klipploggen finns kvar. 409 medan projektet pågår. */
export const deleteRunVod = (runId: number) =>
  apiFetch<FreedSpace>(`/campaign/runs/${runId}/vod`, { method: "DELETE" });

// --- Editorn och fliken Editing (fas 3, blueprint-editing-fliken.md) ---

/** GET /edit: som förut, plus receptet och regelpanelen. */
export const getEdit = (id: number) => api.campaign.clips.edit(id);

/** Flytta klippet till Editing. Servern gör ett förvalt recept om det saknas. */
export const startEditing = (id: number) =>
  apiFetch<RecipeResponse>(`/campaign/clips/${id}/editing`, { method: "POST" });

/** Tillbaka till To review. Receptet tas bort. */
export const stopEditing = (id: number) => apiFetch<unknown>(`/campaign/clips/${id}/editing`, { method: "DELETE" });

/** Spara receptet. 409 (err.status) när base_version inte är den sparade versionen. */
export const saveRecipe = (id: number, recipe: Recipe, baseVersion: number) =>
  apiFetch<RecipeResponse>(`/campaign/clips/${id}/edit`, {
    method: "PUT",
    body: JSON.stringify({ recipe, base_version: baseVersion }),
  });

/** Klar: renderar och kör regelkontrollen. 400 när regelpanelen har rött, 409 när något annat pågår. */
export const finishRecipe = (id: number) =>
  apiFetch<CampaignClip & { moved_to: "posta" | "granska" }>(`/campaign/clips/${id}/edit/done`, { method: "POST" });

export const getPresets = () => apiFetch<PresetList>("/campaign/edit/presets");

/** Ljudvågen för källans tid start-end, toppar 0-1. */
export const getWaveform = (id: number, start: number, end: number, buckets = 400) =>
  apiFetch<{ start: number; end: number; peaks: number[] }>(
    `/campaign/clips/${id}/edit/waveform?start=${start}&end=${end}&buckets=${buckets}`
  );

/** Chattens antal meddelanden per del. Tom lista när chatten saknas. */
export const getChat = (id: number, start: number, end: number, buckets = 200) =>
  apiFetch<{ start: number; end: number; counts: number[] }>(
    `/campaign/clips/${id}/edit/chat?start=${start}&end=${end}&buckets=${buckets}`
  );

/** Tre rubriker från Claude (kostar lite budget). warning: de kanske inte öppnar en fråga. Den spärrar inget. */
export const suggestHeadlines = (id: number) =>
  apiFetch<{ suggestions: string[]; warning?: string }>(`/campaign/clips/${id}/edit/headlines`, { method: "POST" });

/** Index för nyckelorden i undertexten, från Claude Haiku (kostar lite budget). */
export const suggestKeywords = (id: number) =>
  apiFetch<{ indices: number[] }>(`/campaign/clips/${id}/edit/keywords`, { method: "POST" });

/** Servern svarar {"templates": [...]}. */
export const listTemplates = async () =>
  (await apiFetch<{ templates: EditTemplate[] }>("/campaign/edit/templates")).templates;

export const saveTemplate = (name: string, part: EditTemplate["part"]) =>
  apiFetch<EditTemplate>("/campaign/edit/templates", { method: "POST", body: JSON.stringify({ name, part }) });

export const deleteTemplate = (templateId: number) =>
  apiFetch<unknown>(`/campaign/edit/templates/${encodeURIComponent(templateId)}`, { method: "DELETE" });

/** skipped: klipp som inte är i Editing, renderas eller inte tål mallen, med skälet. */
export const applyTemplate = (templateId: number, clipIds: number[]) =>
  apiFetch<{ applied: number[]; skipped: { clip_id: number; reason: string }[] }>(`/campaign/edit/templates/${encodeURIComponent(templateId)}/apply`, {
    method: "POST",
    body: JSON.stringify({ clip_ids: clipIds }),
  });

/** Klippen i Editing. profile: bara den kampanjens. */
export const listEditing = (profile?: string) =>
  apiFetch<EditingItem[]>(`/campaign/editing${profile ? `?profile=${encodeURIComponent(profile)}` : ""}`);

/** Källfilen med Range, för videon i spelaren. */
export const editSourceUrl = (id: number) => `${PROXY}/campaign/clips/${id}/edit/source`;

/** En exakt bildruta (PNG) ur det sparade receptet vid tiden t på det färdiga klippet. */
export const editFrameUrl = (id: number, t: number, w?: number, h?: number) =>
  `${PROXY}/campaign/clips/${id}/edit/frame?t=${t}${w ? `&w=${w}` : ""}${h ? `&h=${h}` : ""}`;

/** Typsnittsfilen ur campaign/fonts/. url från getPresets är redan en sökväg på servern: använd api.campaign.proxied. */
export const fontUrl = (file: string) => `${PROXY}/campaign/edit/fonts/${encodeURIComponent(file)}`;

// --- Editorn version 2 (fas 5): musikbiblioteket, media, automatiska klipp och face ---

/** Låtarna i klippets kampanjmapp musik/<kampanj>/ och stämningarna. */
export const listMusic = (clipId: number) => apiFetch<MusicLibrary>(`/campaign/music?clip_id=${clipId}`);

/** Lägg till en låt i klippets kampanjmapp. form: file, clip_id, title, mood, bpm (valfri), license, source_url (valfri). 400 utan licens. */
export const addMusic = (form: FormData) => apiFetch<MusicTrackInfo>("/campaign/music", { method: "POST", body: form });

/** id "<kampanj>/<fil>": varje del kodas för sig, snedstrecket behålls. */
const musicPath = (id: string) => id.split("/").map(encodeURIComponent).join("/");

/** Spara licens, stämning och BPM för en låt som redan ligger i mappen. 400 utan licens. */
export const updateMusic = (id: string, info: { title?: string | null; mood: string; bpm?: number | null; license: string; source_url?: string | null }) =>
  apiFetch<MusicTrackInfo>(`/campaign/music/${musicPath(id)}`, { method: "PUT", body: JSON.stringify(info) });

/** Låtens ljudfil med Range, för förhandslyssning och spelaren. */
export const musicFileUrl = (id: string) => `${PROXY}/campaign/music/${musicPath(id)}/file`;

/** Claude Haikus låtförslag för klippet (kostar lite budget). 400 när biblioteket är tomt. */
export const suggestMusic = (clipId: number) =>
  apiFetch<{ track_id: string; why: string }>(`/campaign/clips/${clipId}/edit/music-suggest`, { method: "POST" });

/** Effekterna i receptet på nivån level, eller bort med dem. Sparar inget: svaret läggs i historiken. note: text till Robin. */
export const clipEffects = (clipId: number, recipe: Recipe, level: EffectsLevel, remove = false) =>
  apiFetch<{ recipe: Recipe; moments: { t: number; text: string }[]; note: string | null }>(`/campaign/clips/${clipId}/edit/effects`, {
    method: "POST",
    body: JSON.stringify({ recipe, level, remove }),
  });

/** Klippets uppladdade bilder och videor. Servern svarar {"files": [...]}. */
export const listMedia = async (clipId: number) =>
  (await apiFetch<{ files: MediaFile[] }>(`/campaign/clips/${clipId}/edit/media`)).files;

/** Ladda upp en bild eller video (png, jpg, webp, mp4, mov, webm, högst 200 MB). */
export const uploadMedia = (clipId: number, file: File) => {
  const form = new FormData();
  form.append("file", file);
  return apiFetch<MediaFile>(`/campaign/clips/${clipId}/edit/media`, { method: "POST", body: form });
};

/** Mediafilen i receptet (editor_media/<clip_id>/<fil>) som en adress via proxyn. */
export const mediaUrl = (src: string) => `${PROXY}/campaign/edit/media/${src.replace(/^\/*editor_media\//, "")}`;

/** Biblioteket med bakgrundsvideor för läget split, gemensamt för alla klipp. */
export const listBackgrounds = () => apiFetch<BackgroundFile[]>("/campaign/backgrounds");

/** Ladda upp en bakgrundsvideo (mp4, mov, webm, högst 500 MB). */
export const uploadBackground = (file: File) => {
  const form = new FormData();
  form.append("file", file);
  return apiFetch<BackgroundFile>("/campaign/backgrounds", { method: "POST", body: form });
};

/** Ansiktets mitt över källans tid start-end: t i källans tid, x andel av källans bredd. Tom lista utan ansikte. */
export const getFaceTrack = async (clipId: number, start: number, end: number) =>
  (await apiFetch<{ points: { t: number; x: number }[] }>(`/campaign/clips/${clipId}/edit/face?start=${start}&end=${end}`)).points;
