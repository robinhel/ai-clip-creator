// The demo mode: with NEXT_PUBLIC_DEMO=1 the web reads sample data from here instead of the API.
// demoFetch answers like the server, from memory only. It never calls fetch, so a demo can never reach an API.
import type { CampaignClip, CampaignProfile, CampaignProject, CampaignRunInfo, CampaignStatus, CampaignSummary, ClipPost, TranscriptionSetting } from "../types";
import type { GeneralSettings, GeneralSettingsBody } from "../generalApi";
import type { AccountList } from "../kontonApi";
import type { Suggestion } from "../suggestionsApi";
import {
  DEMO_NOW,
  KEY_GROUPS,
  PACKS,
  PROFILES,
  SCOUT,
  SETUP,
  STREAMS,
  makeClips,
  makePlan,
  makeProjects,
  makeRuns,
  makeTimeline,
  makeToday,
  picture,
  profileDetail,
  runDetail,
} from "./data";

/** Inlined at build time (see lib/api.ts). */
export const DEMO = process.env.NEXT_PUBLIC_DEMO === "1";

/** The text for everything that needs the app server: keys, accounts, uploads and new projects. */
export const DEMO_OFF = "Demo mode: this needs the app server, so it is turned off in the demo.";

export { DEMO_NOW, picture };

class DemoError extends Error {
  constructor(
    message: string,
    public status: number
  ) {
    super(message);
  }
}

interface Store {
  clips: CampaignClip[];
  profiles: CampaignProfile[];
  submitHelper: boolean;
  /** Settings > Transcription. Only in memory: nothing is downloaded in the demo. */
  transcription: TranscriptionSetting;
  /** Settings > General. Only in memory. */
  general: GeneralSettings;
  /** Campaigns where the suggestion in Learning is used. */
  used: string[];
}

const GENERAL: GeneralSettings = {
  forbidden_words: ["gambling", "casino"],
  overlay: { required: false, file: null, has_image: false },
  caption: { template: "{title}", hashtags: ["#gaming", "#fyp"] },
};

const TRANSCRIPTION: TranscriptionSetting = {
  engine: "opper",
  model: "small",
  opper_key: true,
  models: [
    { id: "small", size_gb: 0.5, downloaded: false },
    { id: "medium", size_gb: 1.5, downloaded: false },
    { id: "large-v3", size_gb: 3, downloaded: false },
  ],
};

let store: Store | null = null;

function state(): Store {
  store ??= { clips: makeClips(), profiles: PROFILES.map((p) => ({ ...p })), submitHelper: true, transcription: TRANSCRIPTION, general: GENERAL, used: [] };
  return store;
}

/** Back to the sample data as it was. For tests. */
export function resetDemo() {
  store = null;
}

const TIKTOK_SCOPES = ["user.info.basic", "video.upload", "video.publish"];
// Inloggningen på Instagram gäller i cirka 60 dagar.
const INSTAGRAM_EXPIRES = new Date(Date.parse(DEMO_NOW) + 52 * 24 * 60 * 60 * 1000).toISOString();

const runs = () => makeRuns(state().clips);

const WEEK_MS = 7 * 24 * 60 * 60 * 1000;

/** The last 8 weeks, Monday first, as on the server. */
function viewsByWeek(clips: CampaignClip[]) {
  const now = new Date(DEMO_NOW);
  const monday = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate() - ((now.getUTCDay() + 6) % 7));
  return Array.from({ length: 8 }, (_, i) => {
    const start = monday - (7 - i) * WEEK_MS;
    const views = clips
      .filter((c) => c.views && Date.parse(c.updated) >= start && Date.parse(c.updated) < start + WEEK_MS)
      .reduce((sum, c) => sum + (c.views ?? 0), 0);
    return { week: new Date(start).toISOString().slice(0, 10), views };
  });
}

/** The suggestion in Learning: a length that you set yourself. */
const SUGGESTION: Suggestion = {
  field: "length",
  changes: [
    { key: "clip.min_seconds", old_value: 20, new_value: 17 },
    { key: "clip.max_seconds", old_value: 60, new_value: 37 },
  ],
  why: "Top clips are 27 s long (median), low clips 41 s. Risk that this is luck: 2%.",
  clips: 63,
};

const suggestions = (profile: string) => (state().used.includes(profile) ? [] : [SUGGESTION]);

/** What the app learned for a campaign (GET /learning): the views, a suggestion and too few clips to check the score. The rest is empty in the demo. */
function learning(profile: string) {
  const clips = state().clips.filter((c) => c.profile === profile);
  const views = clips
    .flatMap((c) => (c.posts ?? []).map((p) => ({ clip_id: c.id, title: c.title, platform: p.platform, url: p.url, views: p.views, likes: p.likes, created: p.created })))
    .sort((a, b) => (b.created ?? "").localeCompare(a.created ?? ""));
  return { examples: [], yes_rate_weeks: [], reject_reasons: [], views, recreated: { made: 0, yes: 0, rejected: 0 }, suggestions: suggestions(profile), score_check: { state: "too_few", n: 5, needed: 12, waiting: 2, unscored: 0, rho: null, p: null, bands: [], clips: [] } };
}

/** Accounts to learn from (GET /accounts): one made-up account. Checking an account is turned off, like everything that reads TikTok. */
function accounts(): AccountList {
  const day = (n: number) => new Date(Date.parse(DEMO_NOW) - n * 86_400_000).toISOString();
  const url = "https://www.tiktok.com/@nova.sample.clips";
  return {
    accounts: [{
      handle: "nova.sample.clips", url, checked_at: day(1), error: null, posts: 60, mature: 52, median: 900, enough: true,
      trend: { state: "steady", ratio: 1.05 },
      outliers: [{ url: `${url}/video/1`, title: "Nova wins with one second left", views: 41_400, times: 46, length_s: 24, posted_at: day(20) }],
      formats: [{ feature: "length", value: "20-34", n: 18, times: 2.1, p: 0.02 }],
    }],
    suggestions: [],
  };
}

/** The app's own changes to a campaign (GET /changes), newest first. A used suggestion is on top. */
function changes(profile: string) {
  const day = (n: number) => new Date(Date.parse(DEMO_NOW) - n * 86_400_000).toISOString();
  return {
    progress: { measured: 30, needed: 30 },
    changes: [
      ...(state().used.includes(profile) ? SUGGESTION.changes.map((c, i) => ({ ...c, id: 3 + i, why: SUGGESTION.why, at: DEMO_NOW, undone_at: null, status: "active" })).reverse() : []),
      { id: 2, key: "caption.hashtags", old_value: ["#gaming", "#twitch"], new_value: ["#arcraiders", "#gaming", "#twitchclips"], why: "Top clips put the game name first.", at: day(3), undone_at: null, status: "active" },
      { id: 1, key: "clip.max_seconds", old_value: 45, new_value: 32, why: "Shorter clips got 2.4x more views per day.", at: day(5), undone_at: null, status: "changed_by_you" },
    ],
  };
}

/** The whole app, or one campaign with ?profile=. */
function summary(profile: string | null): CampaignSummary & { views_by_week?: { week: string; views: number }[] } {
  const clips = state().clips.filter((c) => !profile || c.profile === profile);
  const counts: Partial<Record<CampaignStatus, number>> = {};
  for (const c of clips) counts[c.status] = (counts[c.status] ?? 0) + 1;
  const posts = clips.flatMap((c) => c.posts ?? []);
  const estimated = posts.reduce((s, p) => s + (p.estimate_usd ?? 0), 0);
  const paid = posts.reduce((s, p) => s + (p.paid_usd ?? 0), 0);
  return {
    budget: {
      month_usd: 4.62,
      month_cap_usd: 200,
      today_usd: 0.31,
      day_cap_usd: 10,
      by_purpose: {
        transkribering: { calls: 41, usd: 1.12 },
        valja: { calls: 28, usd: 2.04 },
        granska: { calls: 11, usd: 1.21 },
        kalibrera: { calls: 4, usd: 0.25 },
      },
    },
    counts,
    todo: [],
    earnings: {
      estimated_usd: Math.round(estimated * 100) / 100,
      paid_usd: Math.round(paid * 100) / 100,
      by_month: [
        { month: "2026-10", usd: 6.4 },
        { month: "2026-11", usd: Math.round(estimated * 100) / 100 },
      ],
      per_clip: clips
        .filter((c) => c.posts?.length)
        .map((c) => ({ id: c.id, views: c.views, usd: c.posts?.[0]?.estimate_usd ?? 0 })),
    },
    disk: { free_gb: 312, total_gb: 500, connected: true, problem: null },
    ...(profile ? { views_by_week: viewsByWeek(clips) } : {}),
  };
}

const projects = () => makeProjects(runs(), state().clips);

function findProject(id: number): CampaignProject {
  const project = projects().find((p) => p.id === id);
  if (!project) throw new DemoError("The project does not exist.", 404);
  return project;
}

function clipList(query: URLSearchParams): CampaignClip[] {
  const runId = query.get("run_id");
  const vod = runId ? `demo-${runId}` : query.get("vod_id");
  const projectId = query.get("project_id");
  const projectVods = projectId ? new Set(findProject(Number(projectId)).files.map((f) => f.vod_id)) : null;
  return state().clips.filter(
    (c) =>
      (!query.get("status") || c.status === query.get("status")) &&
      (!vod || c.vod_id === vod) &&
      (!projectVods || projectVods.has(c.vod_id)) &&
      (!query.get("profile") || c.profile === query.get("profile"))
  );
}

function findClip(id: number): CampaignClip {
  const clip = state().clips.find((c) => c.id === id);
  if (!clip) throw new DemoError("The clip does not exist.", 404);
  return clip;
}

function replaceClip(next: CampaignClip): CampaignClip {
  state().clips = state().clips.map((c) => (c.id === next.id ? next : c));
  return next;
}

/** The clip's status, link and numbers follow its first post, as on the server. */
function withPosts(clip: CampaignClip, posts: ClipPost[]): CampaignClip {
  const first = posts[0];
  return {
    ...clip,
    posts,
    status: first ? first.status : clip.status === "godkand" || clip.status === "postad" ? "godkand" : clip.status,
    url: first?.url ?? null,
    platform: first?.platform ?? null,
    views: first?.views ?? null,
    likes: first?.likes ?? null,
    updated: new Date().toISOString(),
  };
}

function findRun(id: number): CampaignRunInfo {
  const run = runs().find((r) => r.run_id === id);
  if (!run) throw new DemoError("The project does not exist.", 404);
  return run;
}

function findProfile(name: string): CampaignProfile {
  const p = state().profiles.find((q) => q.name === name);
  if (!p) throw new DemoError(`The campaign ${name} cannot be read.`, 400);
  return p;
}

type Handler = (match: string[], query: URLSearchParams, body: unknown) => unknown;

const GET: [RegExp, Handler][] = [
  [/^\/campaign\/summary$/, (_, query) => summary(query.get("profile"))],
  // Nya fas 3: bara läsning. POST, PATCH och DELETE mot paket och plan svarar DEMO_OFF, som postningen.
  [/^\/campaign\/today$/, (_, query) => makeToday(query.get("profile") ?? "", state().clips)],
  [/^\/campaign\/packs$/, (_, query) => ({ packs: PACKS.filter((p) => p.profile === query.get("profile")) })],
  [/^\/campaign\/plan$/, (_, query) => ({ date: DEMO_NOW.slice(0, 10), slots: makePlan(query.get("profile") ?? "", state().clips) })],
  [/^\/campaign\/deleted$/, () => ({ campaigns: [{ id: "ember_old", name: "Ember (old campaign)", earned: 18.4, paid: 12 }] })],
  [/^\/campaign\/cleanup$/, () => ({
    campaigns: state().profiles.map((p) => ({
      profile: p.name, campaign: p.campaign, exists: true, archived: !!(p as { archived?: boolean }).archived, active: p.active,
      work_bytes: 0, out_bytes: 0, vods: [],
    })),
    backups: [], backups_remove_bytes: 0, scheduled_old: 0, scout_hidden: 0,
  })],
  [/^\/campaign\/profiles$/, () => state().profiles],
  [/^\/campaign\/general\/settings$/, () => state().general],
  [/^\/campaign\/general\/winners$/, () => []],
  [/^\/campaign\/profiles\/([^/]+)$/, ([name]) => profileDetail(findProfile(name))],
  [/^\/campaign\/profiles\/([^/]+)\/yaml$/, ([name]) => ({ yaml: `# Sample campaign (demo mode)\nname: ${name}\nchannel: ${findProfile(name).channel}\n` })],
  [/^\/campaign\/profiles\/([^/]+)\/examples$/, () => ({ source: null, problem: "Demo mode: no example clips in the sample data.", clips: [], earners: [] })],
  [/^\/campaign\/profiles\/([^/]+)\/material$/, ([name]) =>
    runs()
      .filter((r) => r.profile === name)
      .map((r) => ({ vod_id: r.vod_id, title: r.title, kind: r.project_id != null ? "local" : "twitch", created: r.created, duration_s: r.duration_s, has_video: false, has_transcript: r.status === "done", clips: Object.values(r.clip_counts).reduce((a, b) => a + (b ?? 0), 0), run_id: r.run_id }))],
  [/^\/campaign\/profiles\/([^/]+)\/chats$/, () => []],
  // No viral clips yet: enough for Learning to open.
  [/^\/campaign\/profiles\/([^/]+)\/taste$/, ([name]) => {
    findProfile(name);
    return { taste: null, clips: [], text: "", running: false, error: null, efterlikna: null };
  }],
  [/^\/campaign\/profiles\/([^/]+)\/learning$/, ([name]) => learning(findProfile(name).name)],
  [/^\/campaign\/profiles\/([^/]+)\/accounts$/, ([name]) => {
    findProfile(name);
    return accounts();
  }],
  [/^\/campaign\/profiles\/([^/]+)\/changes$/, ([name]) => {
    return changes(findProfile(name).name); // 400 for a campaign that does not exist, as on the server
  }],
  [/^\/campaign\/profiles\/([^/]+)\/reframe$/, () => ({ mode: "stacked", split_ratio: 0.36, webcam_rect: [1440, 0, 480, 270], webcam_rects: [[1440, 0, 480, 270]], gameplay_rect: [240, 0, 1440, 1080], source_width: 1920, source_height: 1080, webcam_aspect: 16 / 9, gameplay_aspect: 4 / 3 })],
  [/^\/campaign\/runs$/, () => runs()],
  [/^\/campaign\/runs\/(\d+)$/, ([id]) => runDetail(findRun(Number(id)))],
  [/^\/campaign\/runs\/(\d+)\/timeline$/, ([id]) => makeTimeline(findRun(Number(id)), state().clips)],
  [/^\/runs\/(\d+)$/, ([id]) => {
    const r = findRun(Number(id));
    return { id: r.run_id, vod_id: r.vod_id, channel: r.profile, status: r.status, stage: r.stage, error: r.error, prompt_version: "v2", created_at: r.created, updated_at: r.created, clip_count: 0 };
  }],
  [/^\/campaign\/projects$/, () => projects()],
  [/^\/campaign\/projects\/(\d+)$/, ([id]) => findProject(Number(id))],
  [/^\/campaign\/streams$/, () => STREAMS(runs())],
  [/^\/campaign\/vod\/([^/]+)$/, () => {
    throw new DemoError("Demo mode: looking up a Twitch VOD needs the app server. Open a sample project below instead.", 403);
  }],
  [/^\/campaign\/clips$/, (_, query) => clipList(query)],
  [/^\/campaign\/clips\/(\d+)\/transcript$/, ([id]) => ({ text: findClip(Number(id)).title, segments: [] })],
  [/^\/campaign\/clips\/(\d+)\/(tiktok|youtube)$/, () => null],
  [/^\/campaign\/clips\/(\d+)\/instagram$/, () => null],
  [/^\/campaign\/clips\/(\d+)\/accounts$/, () => ({ multi: false, max_accounts: 1, accounts: [{ account: "demo-tiktok", name: "Sample TikTok account", state: "free", at: null, text: null }] })],
  [/^\/campaign\/clips\/(\d+)\/edit$/, ([id]) => ({ clip_id: Number(id), title: findClip(Number(id)).title, original: null, trim: null, min_s: 20, max_s: 60, editable: false, reason: DEMO_OFF })],
  [/^\/campaign\/schedule$/, () => []],
  [/^\/campaign\/preferences$/, () => ({ submit_helper: state().submitHelper })],
  [/^\/campaign\/scout$/, () => SCOUT],
  [/^\/campaign\/scout\/country$/, () => ({ country: "SE", choices: [{ code: "SE", name: "Sweden" }, { code: "US", name: "United States" }, { code: "GB", name: "United Kingdom" }] })],
  [/^\/campaign\/setup$/, () => ({ checks: SETUP })],
  [/^\/campaign\/keys$/, () => ({ groups: KEY_GROUPS })],
  [/^\/campaign\/transcription$/, () => state().transcription],
  [/^\/campaign\/accounts$/, () => ({
    tiktok: [{ id: "demo-tiktok", name: "Sample TikTok account", connected: true, used_by: [{ name: "nova_plays", streamer: "Nova" }] }],
    youtube_shorts: [],
  })],
  // Samma kopplade konto som under Settings, så att utkast och direkt publicering går att välja i demon.
  [/^\/campaign\/tiktok\/status$/, () => ({
    configured: true, connected: true, display_name: "Sample TikTok account", avatar_url: null, scopes: TIKTOK_SCOPES, refresh_expires_at: null,
    pending_24h: 0, pending_limit: 5,
    accounts: [{ open_id: "demo-tiktok", display_name: "Sample TikTok account", avatar_url: null, scopes: TIKTOK_SCOPES, connected: true, refresh_expires_at: null, pending_24h: 0, can_publish: true }],
  })],
  [/^\/campaign\/tiktok\/accounts\/([^/]+)\/creator_info$/, ([openId]) => ({
    open_id: decodeURIComponent(openId), nickname: "Sample TikTok account", username: "nova_plays", avatar_url: null,
    privacy_level_options: ["PUBLIC_TO_EVERYONE", "MUTUAL_FOLLOW_FRIENDS", "SELF_ONLY"], comment_disabled: false, duet_disabled: false, stitch_disabled: false, max_video_post_duration_sec: 600,
  })],
  [/^\/campaign\/youtube\/status$/, () => ({ configured: false, accounts: [], uploads_today: 0 })],
  // Ett kopplat exempelkonto, så att Upload to Instagram går att välja i demon. Själva uppladdningen är avstängd som de andra.
  [/^\/campaign\/instagram\/status$/, () => ({
    configured: true, redirect_uri: "http://127.0.0.1:8000/campaign/instagram/callback/",
    accounts: [{ ig_user_id: "demo-instagram", username: "nova_plays", name: "Nova", avatar_url: null, page_name: "Nova Plays", connected: true, needs_login: false, expires_at: INSTAGRAM_EXPIRES }],
  })],
  [/^\/campaign\/instagram\/accounts\/([^/]+)\/limit$/, ([id]) => ({ ig_user_id: decodeURIComponent(id), quota_usage: 3, quota_total: 50 })],
  [/^\/campaign\/live$/, () => []],
  [/^\/campaign\/uploads\/options$/, () => ({ fonts: [], stickers: [], overlays: [], overlay_locked: false, max_start_cut_s: 0, min_seconds: 10, hook_text: true, framings: ["fill"], music: [] })],
];

let nextPost = 2000;

const WRITE: [string, RegExp, Handler][] = [
  ["PATCH", /^\/campaign\/clips\/(\d+)$/, ([id], _, body) => {
    const patch = (body ?? {}) as Partial<CampaignClip>;
    return replaceClip({ ...findClip(Number(id)), ...patch, updated: new Date().toISOString() });
  }],
  ["POST", /^\/campaign\/clips\/(\d+)\/posts$/, ([id], _, body) => {
    const clip = findClip(Number(id));
    const { platform, url } = body as { platform: ClipPost["platform"]; url: string };
    const now = new Date().toISOString();
    const post: ClipPost = {
      id: nextPost++, clip_id: clip.id, platform, url, status: "postad", views: null, likes: null, comments: null, shares: null,
      paid_usd: null, created: now, updated: now, engagement: null, estimate_usd: null, account: null, prev_status: null,
    };
    return replaceClip(withPosts(clip, [...(clip.posts ?? []), post]));
  }],
  ["PATCH", /^\/campaign\/posts\/(\d+)$/, ([id], _, body) => {
    const clip = state().clips.find((c) => c.posts?.some((p) => p.id === Number(id)));
    if (!clip) throw new DemoError("The post does not exist.", 404);
    const posts = (clip.posts ?? []).map((p) => (p.id === Number(id) ? { ...p, ...(body as Partial<ClipPost>), updated: new Date().toISOString() } : p));
    return replaceClip(withPosts(clip, posts));
  }],
  ["DELETE", /^\/campaign\/posts\/(\d+)$/, ([id]) => {
    const clip = state().clips.find((c) => c.posts?.some((p) => p.id === Number(id)));
    if (!clip) throw new DemoError("The post does not exist.", 404);
    return replaceClip(withPosts(clip, (clip.posts ?? []).filter((p) => p.id !== Number(id))));
  }],
  ["POST", /^\/campaign\/profiles\/([^/]+)\/learning\/suggestions$/, ([name]) => {
    const profile = findProfile(name).name;
    if (suggestions(profile).length === 0) throw new DemoError("This suggestion is no longer there. Reload the page.", 409);
    state().used = [...state().used, profile];
    return { changed: SUGGESTION.changes.length, message: "Saved. From now on the app can change this by itself. You can undo it below." };
  }],
  ["PUT", /^\/campaign\/general\/settings$/, (_, __, body) => {
    const { overlay, ...rest } = body as GeneralSettingsBody;
    return (state().general = { ...rest, overlay: { ...overlay, has_image: state().general.overlay.has_image } });
  }],
  ["PUT", /^\/campaign\/preferences$/, (_, __, body) => {
    state().submitHelper = !!(body as { submit_helper?: boolean })?.submit_helper;
    return { submit_helper: state().submitHelper };
  }],
  ["PUT", /^\/campaign\/transcription$/, (_, __, body) => {
    // Samma kontroll som servern: ett objekt med engine och/eller model, inget annat.
    const change = (body && typeof body === "object" && !Array.isArray(body) ? body : {}) as { engine?: unknown; model?: unknown };
    const { engine, model } = change;
    if ((engine !== undefined && engine !== "opper" && engine !== "local") ||
        (model !== undefined && !TRANSCRIPTION.models.some((m) => m.id === model)) || (engine === undefined && model === undefined) ||
        Object.keys(change).some((key) => key !== "engine" && key !== "model")) {
      throw new DemoError("Choose opper or local, and small, medium or large-v3.", 400);
    }
    state().transcription = { ...state().transcription, ...(change as Partial<TranscriptionSetting>) };
    return state().transcription;
  }],
  ["PUT", /^\/campaign\/profiles\/([^/]+)\/active$/, ([name], _, body) => {
    const active = !!(body as { active?: boolean })?.active;
    state().profiles = state().profiles.map((p) => (p.name === name ? { ...p, active } : p));
    return profileDetail(findProfile(name));
  }],
  // Archive turns the campaign off. Restore leaves it off, as on the server.
  ["PUT", /^\/campaign\/profiles\/([^/]+)\/archived$/, ([name], _, body) => {
    const archived = !!(body as { archived?: boolean })?.archived;
    findProfile(name);
    state().profiles = state().profiles.map((p) => (p.name === name ? { ...p, archived, active: false } : p));
    return profileDetail(findProfile(name));
  }],
  ["POST", /^\/campaign\/scout\/[^?]+\/(dismiss|undismiss)$/, () => ({})],
];

function parseBody(body: RequestInit["body"]): unknown {
  if (typeof body !== "string") return undefined;
  try {
    return JSON.parse(body);
  } catch {
    return undefined;
  }
}

/** Answers a call to the API (the path after /api) from the sample data. A write changes only the memory. */
export async function demoFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const url = new URL(path, "http://demo.invalid");
  const method = (init.method ?? "GET").toUpperCase();
  const body = parseBody(init.body);
  // A copy, so that a page that changes what it got does not change the sample data.
  const answer = (value: unknown) => (value === undefined ? undefined : JSON.parse(JSON.stringify(value))) as T;

  if (method === "GET" || method === "HEAD") {
    for (const [pattern, handler] of GET) {
      const match = url.pathname.match(pattern);
      if (match) return answer(handler(match.slice(1), url.searchParams, body));
    }
    throw new DemoError("Demo mode: there is no sample data for this part.", 404);
  }
  for (const [m, pattern, handler] of WRITE) {
    const match = url.pathname.match(pattern);
    if (m === method && match) return answer(handler(match.slice(1), url.searchParams, body));
  }
  throw new DemoError(DEMO_OFF, 403);
}
