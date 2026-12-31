import type { Suggestion } from "./suggestionsApi";

export type RunStatus = "pending" | "running" | "done" | "failed";

export interface Run {
  id: number;
  vod_id: string;
  channel: string;
  status: RunStatus;
  stage: string | null;
  error: string | null;
  prompt_version: string;
  created_at: string;
  updated_at: string;
  clip_count: number;
}

// Kampanjlagret (campaign/api.py)

import type { Recipe, RuleCheck } from "./recipe";

export type CampaignStatus =
  | "redigeras"
  | "renderad"
  | "underkand"
  | "godkand"
  | "nekad"
  | "postad"
  | "postad_utan_lank"
  | "inskickad"
  | "analytics_inskickad"
  | "betald";

export type Platform = "tiktok" | "youtube_shorts" | "instagram_reels";

export interface CampaignFormat {
  id: string;
  name: string;
  description: string;
}

export interface CampaignProfile {
  name: string;
  streamer: string;
  campaign: string;
  language: string;
  channel: string;
  formats: CampaignFormat[];
  problems: string[];
  ready: boolean;
  /** false = avstängd: kampanjen syns bara under Kampanjer, inte på Hem, Projekt, Att posta och Statistik. */
  active: boolean;
  /** Kampanjens tillåtna klipplängd i sekunder. null om inställningsfilen saknas. */
  clip_min_s: number | null;
  clip_max_s: number | null;
}

export interface CampaignRunCreate {
  profile: string;
  /** En Twitch-VOD. Annars url. */
  vod_id?: string;
  /** En videolänk var som helst. profile får vara "_ingen", General. */
  url?: string;
  game?: string;
  start_s?: number;
  end_s?: number;
  focus?: string;
  min_s?: number;
  max_s?: number;
  /** "klipp" gör klippen (förval). "ogonblick" stannar efter urvalet och visar ögonblicken. "sok" söker efter query. */
  mode?: RunMode;
  /** Sökfrågan, 1-200 tecken. Krävs när mode är "sok", annars ignoreras den. */
  query?: string;
}

/** Körningens läge. */
export type RunMode = "klipp" | "ogonblick" | "sok";

/** GET /campaign/vod/{id}: fakta om en Twitch-VOD innan körningen. */
export interface VodInfo {
  vod_id: string;
  title: string;
  channel: string;
  channel_name: string;
  game: string | null;
  duration_s: number;
  created_at: string;
  thumbnail_url: string | null;
  downloaded: boolean;
  estimate: {
    download_gb: number;
    disk_free_gb: number;
    fits: boolean;
    minutes: number;
    cost_usd: number | null;
    /** Kostnaden delad i Opper och Claude. Saknas hos en äldre server. */
    cost?: CostParts | null;
  };
  /** Kampanjer vars kanal är VOD:ens kanal. */
  campaigns: string[];
  /** Streamen spelas in just nu. Saknas hos äldre servrar. */
  live?: boolean;
  /** Det som stoppar körningen, till exempel att streamen pågår eller att SSD:n saknas. Saknas hos äldre servrar. */
  problems?: string[];
}

/** En rad i GET /campaign/runs. Äldre körningar saknar titel, bild och längd. */
export interface CampaignRunInfo {
  run_id: number;
  vod_id: string;
  profile: string;
  game: string | null;
  focus: string | null;
  min_s: number | null;
  max_s: number | null;
  title: string | null;
  channel_name: string | null;
  thumbnail_url: string | null;
  duration_s: number | null;
  created: string | null;
  status: RunStatus;
  stage: string | null;
  pct: number | null;
  error: string | null;
  clip_counts: Partial<Record<CampaignStatus, number>>;
  /** Projektet för egna filer som körningen hör till. null för Twitch. Saknas hos äldre servrar. */
  project_id?: number | null;
  /** "chat" när kampanjens chatt startade körningen. Saknas hos äldre servrar. */
  origin?: "chat" | null;
}

export type StepStatus = "waiting" | "running" | "done" | "failed";

export interface RunStep {
  id: string;
  label: string;
  status: StepStatus;
  started_at: string | null;
  finished_at: string | null;
  estimate_s: number | null;
  /** Senaste text för steget, annars null. */
  message?: string | null;
}

/** GET /campaign/runs/{id}. */
/** GET /campaign/setup: samma kontroller som python -m campaign check-setup. */
export interface SetupCheck {
  id: string;
  label: string;
  ok: boolean;
  detail: string;
}

/** GET /campaign/keys: bara om nyckeln är sparad, aldrig värdet. */
export interface KeyGroup {
  id: string;
  label: string;
  keys: { name: string; label: string; set: boolean }[];
}

/** POST /campaign/keys/test/twitch, och test i svaret på PUT när en Twitch-nyckel ändrades. */
export interface KeyTest {
  ok: boolean;
  message: string;
}

/** GET /campaign/streams: senaste streams för kampanjernas kanaler, med senaste körningen. */
export interface StreamInfo {
  vod_id: string;
  channel: string;
  channel_name: string;
  title: string;
  game: string | null;
  duration_s: number;
  /** null när Twitch inte skickar datumet. */
  created_at: string | null;
  thumbnail_url: string | null;
  campaigns: string[];
  run_id: number | null;
  run_status: RunStatus | null;
  clip_count: number;
  /** Betyget för att klippa streamen. Saknas hos äldre servrar. */
  view_count?: number;
  viewer_clips?: number | null;
  live?: boolean;
  score?: number;
  score_parts?: { clips: number; views: number; game: number };
  /** Kort svensk text om signalerna som gav poäng. */
  reason?: string;
  recommended?: boolean;
}

/** Uppmätt kostnad för en körning ur budget.db. Abonnemangets anrop kostar 0 dollar. */
export interface CampaignRunCost {
  usd: number;
  calls: { api: number; abonnemang: number };
}

export interface CampaignRunDetail extends CampaignRunInfo {
  /** Senaste händelsens text, till exempel "Del 3 av 8". */
  message?: string | null;
  /** Del av VOD:en i sekunder. 0 och 0 betyder hela VOD:en; end_s 0 betyder till slutet. */
  start_s?: number | null;
  end_s?: number | null;
  steps: RunStep[];
  eta_s: number | null;
  cost_estimate_usd: number | null;
  cost_estimate?: CostParts | null;
  /** Varför Kör igen inte går, till exempel att källfilen till en egen fil är borta. null när det går. */
  retry_problem?: string | null;
  /** Jobb som går på en klar video, till exempel "short-clips". null när inget jobb går. Texten står i message. */
  job?: string | null;
}

export interface ClipTranscript {
  text: string;
  segments: { start: number; end: number; text: string }[];
}

export interface CampaignClip {
  id: number;
  vod_id: string;
  profile: string;
  start_s: number | null;
  end_s: number | null;
  title: string;
  format: string | null;
  signals: string[];
  filename: string;
  caption: string;
  status: CampaignStatus;
  problems: string[];
  warnings: string[];
  review: Record<string, unknown> | null;
  platform: Platform | null;
  url: string | null;
  views: number | null;
  likes: number | null;
  comments: number | null;
  shares: number | null;
  note: string | null;
  /** Robins orsak till Nej: en av REJECT_REASONS, eller "Other: <text>". null utan orsak. Saknas hos äldre servrar. */
  reject_reason?: string | null;
  created: string;
  updated: string;
  engagement: number | null;
  engagement_min: number | null;
  /** Kampanjens minsta visningar. Under dem går statistiken inte att skicka in. */
  min_views?: number | null;
  video_url: string;
  /** JPEG ur klippet, samma ?v= som video_url. Saknas hos äldre servrar. */
  poster_url?: string | null;
  /** Claudes betyg 0–99, null för äldre klipp. */
  score: number | null;
  /** Claudes motivering, tom för äldre klipp. */
  reason: string;
  /** Claudes delpoäng 0–25 vardera. null när Claude inte gav dem (äldre klipp, snabbläget). Saknas hos äldre servrar. */
  subscores?: ClipSubscores | null;
  /** En mening på svenska som förklarar poängen, till exempel "Stark hook (22/25) ...". null eller saknas: ingen förklaring. */
  score_why?: string | null;
  /** Ett inlägg per plattform. Klippets status, länk och siffror räknas fram ur dem. Saknas hos äldre servrar. */
  posts?: ClipPost[];
  /** Kampanjens sida i Content Rewards (https), annars null. Saknas hos äldre servrar. */
  content_rewards_url?: string | null;
  /** Plattformarna kampanjen postar på. Saknas hos äldre servrar: alla. */
  platforms?: Platform[];
  /** Id för klippet som den här versionen gjordes av. null eller saknas: inte en version. */
  version_of?: number | null;
  /** Texten i bilden. "" eller null: titeln står där (äldre klipp). Saknas hos äldre servrar. */
  headline?: string | null;
  /** Klippets längd i sekunder. null: okänd. Saknas hos äldre servrar. */
  length_s?: number | null;
  /** Länderna kampanjen vill nå, i ord, till exempel "Tier 1-länder". Saknas hos äldre servrar. */
  audience_countries?: string | null;
  /** Kampanjen är avstängd (active: false). Statistik visar då bara klippet om det är postat. Saknas hos äldre servrar. */
  campaign_off?: boolean;
  /** Namnet på formatmallen klippet gjordes i. null eller "": ingen mall. Inte kampanjens format. Saknas hos äldre servrar. */
  viral_format?: string | null;
}

export type StickerPosition = "top_left" | "top_right" | "center" | "bottom_left" | "bottom_right";

/** Klistermärket i en ny version: en PNG ur stickers/, var och när den syns. */
export interface VersionSticker {
  file: string;
  position: StickerPosition;
  start_s: number;
  duration_s: number;
}

/** GET /campaign/clips/{id}/versions/options. defaults är kontots fasta stil eller kampanjens standard. */
export interface VersionOptions {
  allowed: boolean;
  reason: string | null;
  fonts: { name: string; label: string }[];
  stickers: { file: string; url: string }[];
  overlays: { file: string; url: string }[];
  /** Kampanjen kräver sin egen overlay; den går inte att byta. */
  overlay_locked: boolean;
  /** Startpunkten räknad från originalets start. 0 eller negativ: tidigaste, tidigare än originalet. */
  min_start_cut_s: number;
  max_start_cut_s: number;
  /** Så långt flyttad startpunkt, tidigare eller senare, är en ny startpunkt (eget bidrag). */
  new_start_s: number;
  /** Originalets hook, tom om titeln är en platshållare. */
  hook: string;
  /** Hookarna på originalet och alla dess versioner. */
  hooks_used: string[];
  /** false: kampanjen visar ingen hook i bilden, så bara startpunkten räknas. */
  hook_text: boolean;
  /** Originalfilen med Range-stöd, null när versionen inte går att göra. */
  original_url: string | null;
  /** Originalets start i originalfilen. */
  in_s: number;
  /** Klippet har ett inlägg utan konto; det kan redan ligga på kontot. */
  account_warning: string | null;
  speeds: number[];
  filters: string[];
  /** font null: originalets. overlay null: kampanjens overlay (eller ingen, om kampanjen inte har någon). */
  defaults: { font: string | null; overlay: string | null; sticker: VersionSticker | null; start_cut_s: number };
}

/** GET /campaign/uploads/options. Samma bilder som en ny version, efter kampanjens regler. */
export interface UploadOptions {
  fonts: { name: string; label: string }[];
  stickers: { file: string; url: string }[];
  overlays: { file: string; url: string }[];
  /** Kampanjen kräver sin egen overlay; den går inte att byta. */
  overlay_locked: boolean;
  max_start_cut_s: number;
  /** Kampanjens kortaste klipp i sekunder. */
  min_seconds: number;
  /** false: kampanjen bränner inte in rubriken, så fonten syns inte där. */
  hook_text: boolean;
  /** fill: fyll 9:16 och skär bort kanterna. fit: hela bilden på en suddig bakgrund. */
  framings: string[];
}

/** POST /campaign/clips/{id}/versions. Svaret har varningen i warnings när ny hook och ny startpunkt saknas. */
export interface VersionCreate {
  platform: "tiktok" | "youtube";
  account: string;
  /** null: samma font som originalet. */
  font: string | null;
  /** Negativ: tidigare än originalet. Slutet ligger kvar. */
  start_cut_s: number;
  /** null eller tom: originalets hook, rubrik och caption. */
  hook: string | null;
  /** null: kampanjens overlay. */
  overlay: string | null;
  sticker: VersionSticker | null;
  mirror: boolean;
  speed: number;
  filter: string;
  /** -0,3–0,3, ovanpå filtret. */
  brightness: number;
  /** -0,5–0,5, ovanpå filtret. */
  saturation: number;
}

export type TranscribeEngine = "opper" | "local";
export type LocalWhisperModel = "small" | "medium" | "large-v3";

/** GET och PUT /campaign/transcription: vem som transkriberar. Inget av det är hemligt. */
export interface TranscriptionSetting {
  engine: TranscribeEngine;
  model: LocalWhisperModel;
  opper_key: boolean;
  /** Modellerna som går att välja; downloaded: ligger modellen redan i Hugging Face-cachen? */
  models: { id: LocalWhisperModel; size_gb: number; downloaded: boolean }[];
}

/** GET och PUT /campaign/preferences. */
export interface Preferences {
  /** Hjälpen att skicka in i Content Rewards. */
  submit_helper: boolean;
}

export interface ClipSubscores {
  hook: number;
  engagement: number;
  value: number;
  shareability: number;
  /** Nya fas 2, 0-25. Saknas hos gamla klipp. */
  story?: number;
  payoff?: number;
  arc?: number;
  opening?: number;
  /** Berättelsebetyget: det lägsta av hook, story och payoff. */
  narrative?: number;
  /** Förändringsbågen, till exempel "cocky_fail". "none" när klippet saknar båge. */
  arc_type?: string;
}

export type PostStatus = "postad" | "inskickad" | "analytics_inskickad" | "betald";

export interface ClipPost {
  id: number;
  clip_id: number;
  platform: Platform;
  url: string;
  status: PostStatus;
  views: number | null;
  likes: number | null;
  comments: number | null;
  shares: number | null;
  /** Vad Whop faktiskt betalade för inlägget. */
  paid_usd: number | null;
  created: string;
  updated: string;
  engagement: number | null;
  estimate_usd: number | null;
  /** open_id eller channel_id. null: loggat för hand utan konto. Saknas hos äldre servrar. */
  account?: string | null;
  /** Statusen före den senaste, så att Ångra på Betald går tillbaka dit. Saknas hos äldre servrar. */
  prev_status?: PostStatus | null;
  // Fler mått, ifyllda från TikTok Studio. De saknas hos äldre servrar.
  /** Genomsnittlig tittartid i sekunder. */
  avg_watch_s?: number | null;
  /** Andel som ser klart, 0–100. */
  full_pct?: number | null;
  /** Andel visningar från För dig, 0–100. */
  fyp_pct?: number | null;
  /** Andel visningar från kampanjens länder, 0–100. */
  countries_pct?: number | null;
  saves?: number | null;
  /** Inlägget nådde kampanjens minsta visningar inom 7 dagar. null: okänt. */
  reached_min_7d?: boolean | null;
}

export type ClipAccountState = "free" | "scheduled" | "posted";

/** Ett av kampanjens konton för klippet. Okopplat konto: account är profilens text och name null. */
export interface ClipAccount {
  account: string;
  name: string | null;
  state: ClipAccountState;
  at: string | null;
  text: string | null;
}

/** GET /campaign/clips/{id}/accounts. multi: kampanjen listar minst 2 konton på plattformen. */
export interface ClipAccounts {
  multi: boolean;
  max_accounts: number;
  accounts: ClipAccount[];
}

/** POST /campaign/clips/{id}/variant: en ny text som skiljer sig från klippets andra konton. */
export interface ClipVariant {
  title: string;
  caption: string;
  description: string | null;
}

export type ClipPostPatch = Partial<
  Pick<
    ClipPost,
    "status" | "url" | "views" | "likes" | "comments" | "shares" | "paid_usd" | "avg_watch_s" | "full_pct" | "fyp_pct" | "countries_pct" | "saves"
  >
>;

export type CampaignClipPatch = Partial<
  Pick<
    CampaignClip,
    | "status"
    | "caption"
    | "title"
    | "format"
    | "platform"
    | "url"
    | "views"
    | "likes"
    | "comments"
    | "shares"
    | "note"
    | "reject_reason"
  >
>;

export interface CampaignSummary {
  budget: {
    month_usd: number;
    month_cap_usd: number;
    today_usd: number;
    day_cap_usd: number;
    by_purpose: Record<string, { calls: number; usd: number }>;
  };
  counts: Partial<Record<CampaignStatus, number>>;
  todo: string[];
  /** Saknas hos äldre servrar. */
  earnings?: {
    estimated_usd: number;
    paid_usd: number;
    by_month: { month: string; usd: number }[];
    per_clip: { id: number; views: number | null; usd: number }[];
  };
  /** connected är false när work/ eller out/ är en länk till en SSD som inte sitter i. Saknas hos äldre servrar. */
  disk?: { free_gb: number; total_gb: number; connected?: boolean; problem?: string | null };
}

/** Postade klipp i ett viralt format (GET /campaign/viral-formats). Ett klipps visningar är summan av dess inlägg. */
export interface FormatStats {
  /** Formatmallens namn. null: klippen utan format. */
  viral_format: string | null;
  posted: number;
  /** Klipp med visningar ifyllda. Median, snitt och andel gäller dem; null när inget klipp har visningar. */
  with_views: number;
  median_views: number | null;
  avg_views: number | null;
  /** Klipp med minst 2 000 visningar. */
  reached: number;
  reached_pct: number | null;
  /** Alla gilla, kommentarer och delningar i procent av alla visningar. null utan visningar. */
  engagement: number | null;
}

/** Ett kopplat TikTok-konto. connected false: inloggningen har gått ut. */
export interface TikTokAccount {
  open_id: string;
  display_name: string | null;
  avatar_url: string | null;
  scopes: string[];
  connected: boolean;
  refresh_expires_at: string | null;
  pending_24h: number;
  /** Har scopet video.publish och kan publicera direkt. Saknas hos äldre servrar. */
  can_publish?: boolean;
}

export type TikTokPrivacy = "PUBLIC_TO_EVERYONE" | "MUTUAL_FOLLOW_FRIENDS" | "FOLLOWER_OF_CREATOR" | "SELF_ONLY";

/** GET /campaign/tiktok/accounts/{open_id}/creator_info, färskt från TikTok. */
export interface TikTokCreatorInfo {
  open_id: string;
  nickname: string | null;
  username: string | null;
  avatar_url: string | null;
  privacy_level_options: TikTokPrivacy[];
  comment_disabled: boolean;
  duet_disabled: boolean;
  stitch_disabled: boolean;
  max_video_post_duration_sec: number;
}

/** POST /campaign/clips/{id}/tiktok. Utan mode: utkast. */
export interface TikTokSendBody {
  open_id?: string;
  mode?: "draft" | "direct";
  title?: string;
  privacy_level?: TikTokPrivacy;
  allow_comment?: boolean;
  allow_duet?: boolean;
  allow_stitch?: boolean;
  brand_organic?: boolean;
  brand_content?: boolean;
  /** Omslaget, sekunder in i det färdiga klippet. Bara i direktläge; null: TikTok väljer. */
  cover_s?: number | null;
}

/** GET /campaign/tiktok/status. Aldrig någon token. Fälten på toppnivå gäller det första kontot. */
export interface TikTokStatus {
  configured: boolean;
  connected: boolean;
  display_name: string | null;
  avatar_url: string | null;
  scopes: string[];
  refresh_expires_at: string | null;
  pending_24h: number;
  pending_limit: number;
  /** Kontona i den ordning de lades till. Saknas hos äldre servrar. */
  accounts?: TikTokAccount[];
}

/** Senaste uppladdningen av ett klipp till TikTok. status: uploading, uploaded, failed eller TikToks egen. */
export interface TikTokUpload {
  clip_id: number;
  publish_id: string;
  status: string;
  error: string | null;
  created: string;
  /** Bara i svaret på POST. */
  message?: string;
  /** Kontot utkastet gick till. Saknas hos äldre servrar. */
  open_id?: string | null;
  display_name?: string | null;
  /** draft eller direct. Saknas hos äldre servrar, som bara gör utkast. */
  mode?: "draft" | "direct";
  privacy_level?: TikTokPrivacy | null;
  post_id?: string | null;
  /** Länken till det publicerade inlägget. null för privata inlägg. */
  post_url?: string | null;
}

/** En kopplad YouTube-kanal. needs_login: inloggningen har gått ut (efter 7 dagar i läget Testing). */
export interface YouTubeChannel {
  channel_id: string;
  title: string | null;
  handle: string | null;
  avatar_url: string | null;
  connected: boolean;
  needs_login: boolean;
}

/** GET /campaign/youtube/status. Aldrig någon token. */
export interface YouTubeStatus {
  configured: boolean;
  accounts: YouTubeChannel[];
  uploads_today: number;
}

export type YouTubePrivacy = "public" | "unlisted" | "private";

/** POST /campaign/clips/{id}/youtube. privacy har inget förval. Servern sätter alltid "not made for kids".
 * Utan tags använder servern klippets taggar. */
export interface YouTubeSendBody {
  channel_id?: string;
  title: string;
  description: string;
  privacy: YouTubePrivacy;
  notify_subscribers: boolean;
  tags?: string[];
}

/** GET /campaign/clips/{id}/youtube/text. Förslag på titel med hashtags, beskrivning och taggar. */
export interface YouTubeText {
  title: string;
  description: string;
  tags: string[];
}

/** Senaste uppladdningen till YouTube, med färsk status. */
export interface YouTubeUpload {
  /** null medan filen laddas upp, eller om uppladdningen misslyckades innan YouTube gav ett id. */
  video_id: string | null;
  url: string | null;
  status: "uploading" | "uploaded" | "processed" | "failed";
  error: string | null;
  privacy: YouTubePrivacy | null;
  channel_id: string | null;
  /** Kanalens namn, inte videons titel. */
  title: string | null;
  /** Bara i svaret på POST. */
  message?: string;
}

/** Ett kopplat Instagram-konto. needs_login: inloggningen har gått ut (efter cirka 60 dagar). */
export interface InstagramAccount {
  ig_user_id: string;
  /** Utan @. */
  username: string | null;
  name: string | null;
  avatar_url: string | null;
  /** Facebook-sidan som kontot hör till. */
  page_name: string | null;
  connected: boolean;
  needs_login: boolean;
  /** ISO-tid då inloggningen går ut. */
  expires_at: string | null;
}

/** GET /campaign/instagram/status. Aldrig någon token. */
export interface InstagramStatus {
  configured: boolean;
  /** Adressen som ska stå i Meta-appen. */
  redirect_uri: string;
  accounts: InstagramAccount[];
}

/** GET /campaign/instagram/accounts/{ig_user_id}/limit: kontots inlägg via API:t det senaste dygnet. */
export interface InstagramLimit {
  ig_user_id: string;
  quota_usage: number;
  quota_total: number;
}

/** POST /campaign/clips/{id}/instagram. ig_user_id null: det enda kopplade kontot. caption null: klippets egen caption. */
export interface InstagramSendBody {
  ig_user_id: string | null;
  caption: string | null;
}

/** Senaste uppladdningen till Instagram. Servern publicerar själv när Instagram har behandlat videon. */
export interface InstagramUpload {
  clip_id: number;
  status: "uploading" | "processing" | "published" | "failed";
  error: string | null;
  created: string;
  ig_user_id: string;
  username: string | null;
  media_id: string | null;
  /** Inläggets länk när status är published. Kan saknas i sällsynta fall. */
  permalink: string | null;
  /** Bara i svaret på POST. */
  message?: string;
}

export type SchedulePlatform = "youtube" | "tiktok" | "instagram";
export type ScheduleStatus = "waiting" | "running" | "done" | "reminded" | "failed" | "cancelled";

/** En schemalagd uppladdning. at är UTC; account är channel_id, open_id eller ig_user_id. */
export interface ScheduledPost {
  id: number;
  clip_id: number;
  clip_title: string | null;
  profile: string;
  platform: SchedulePlatform;
  account: string | null;
  at: string;
  fields: Record<string, unknown>;
  status: ScheduleStatus;
  error: string | null;
  /** Till exempel video_id och url efter en uppladdning. */
  result: Record<string, unknown> | null;
  /** Körd efter tiden, till exempel för att Macen sov. */
  late: boolean;
  /** Väntande post för nära ett annat inlägg på samma konto. Bara en varning: posten är sparad. */
  warning: string | null;
}

/** POST /campaign/clips/{id}/schedule. at har tidszon. fields är tom för en påminnelse om TikTok. */
export interface ScheduleCreate {
  platform: SchedulePlatform;
  at: string;
  account?: string;
  fields: YouTubeSendBody | Omit<TikTokSendBody, "open_id" | "mode"> | Record<string, never>;
}

/** En del av kampanjens betyg, med en kort svensk förklaring. */
export interface ScoutPart {
  key: string;
  label: string;
  points: number;
  max: number;
  fact: string;
  /** Bara delen creator: Claudes fyra frågor om kreatören. Tom när den är okänd eller rättad av Robin. */
  details?: ScoutCreatorQuestion[];
}

/** En av fyra frågor om kreatören, 0–5 poäng med en kort motivering. */
export interface ScoutCreatorQuestion {
  key: string;
  label: string;
  points: number;
  max: number;
  why: string;
}

/** Robins erfarenhet av en arrangör. banned och rejected skriver han själv i scoutens lista. */
export interface OrganizerExperience {
  paid: number;
  rejected: number;
  unpaid: number;
  banned: boolean;
}

/** En kampanj från ClippingAlpha med betyg 0–100. excluded: varför den sorterades bort, annars null. */
export interface ScoutCampaign {
  ref: string;
  title: string;
  brand: string | null;
  score: number;
  parts: ScoutPart[];
  excluded: string | null;
  age_hours: number | null;
  rate_usd: number | null;
  net_rate_usd: number | null;
  budget_left_usd: number | null;
  budget_total_usd: number | null;
  min_views: number | null;
  max_payout_usd: number | null;
  drain_days: number | null;
  // Sant när drain_days är räknat ur dollar kvar och marknadens takt, utan prognos.
  drain_estimated?: boolean;
  platforms: string[];
  mentions_twitch: boolean;
  open_join: boolean | null;
  page_url: string | null;
  join_url: string | null;
  first_seen: string;
  is_new: boolean;
  // Nya fält, valfria eftersom en äldre server saknar dem.
  /** Kreatörens Twitch-login, null när kanalen är okänd. */
  creator_login?: string | null;
  /** Robins egna poäng för kreatören (0–20), null utan rättelse. */
  creator_override?: number | null;
  /** Arrangören (brandSlug), första delen av ref. */
  organizer?: string;
  organizer_experience?: OrganizerExperience;
  /** Varning om arrangören, till exempel att Robin är avstängd. */
  flag?: string | null;
}

/** GET /campaign/scout. Kampanjerna är sorterade på betyg och utan dolda. */
export interface ScoutStatus {
  enabled: boolean;
  updated_at: string | null;
  error: string | null;
  calls_today: number;
  call_limit: number;
  median_views: number;
  median_source: "your posts" | "standard";
  campaigns: ScoutCampaign[];
  excluded: ScoutCampaign[];
}

export type OverlayMode = "full" | "top" | "bottom";
export type TextPosition = "top" | "bottom";
/** Rubrikens stil i bilden: tjock sans-serif eller serif i versaler. */
export type HookStyle = "sans" | "serif";

/** GET /campaign/profiles/{id}: en rad i listan plus detaljerna. */
export interface CampaignProfileDetail extends CampaignProfile {
  /** other_rules i profilen, till exempel "Kommentarer och gilla-markeringar ska vara påslagna". */
  rules: string[];
  /** Hur klippen godkänns, ur profilens approval. */
  approval: string | null;
  /** https-länkar ur profilens links, annars null. */
  links: { content_rewards: string | null; analytics_form: string | null };
  overlay: {
    file: string | null;
    required: boolean;
    mode: OverlayMode;
    exists: boolean;
    url: string;
    width: number | null;
    height: number | null;
  };
  /** hook_style saknas hos äldre servrar: sans. */
  on_screen_text: { text: string; position: TextPosition; required: boolean; hook_style?: HookStyle };
  safe_zone: { top: number; bottom: number };
  caption: {
    template: string;
    hashtags: string[];
    must_include: string[];
    /** Egen rad efter texten, till exempel "#ad #blizzardpartner". Saknas hos äldre servrar. */
    tag_line?: string | null;
    max_extra_hashtags?: number | null;
  };
  payment: { cpm_usd: number | null; min_views: number | null; max_payout_per_clip_usd: number | null };
  clipsmith_config: string | null;
}

/** GET /campaign/profiles/{id}/examples: kampanjens bästa klipp och klippare från Content Rewards. */
export interface CampaignExamples {
  /** Länken till kampanjen i Content Rewards, eller null. */
  source: string | null;
  /** Varför inget kan visas, till exempel att länken saknas. */
  problem: string | null;
  clips: {
    rank: number;
    platform: string;
    views: number;
    name: string | null;
    /** Klipparens plats bland de tre som tjänat mest, annars null. */
    earner_rank: number | null;
    post_url: string | null;
    video_url: string | null;
    thumbnail_url: string | null;
    title: string;
  }[];
  earners: { rank: number; name: string; earned_usd: number; views: number; approved: number }[];
}

/** Ett viralt klipp från någon annan (campaign/viral.py). */
export interface ViralClip {
  id: string;
  source: "twitch" | "content_rewards" | "link";
  url: string;
  video_url: string | null;
  title: string | null;
  creator: string | null;
  views: number | null;
  posted_at: string | null;
  views_per_day: number | null;
  /** Hur många gånger fler visningar än kanalens vanliga klipp. */
  outlier: number | null;
  duration: number | null;
  /** Var i originalströmmen klippet kommer ifrån, eller null när det inte hittades. */
  location: { vod_id: string; start_s: number; end_s: number; method: string; confidence: number } | null;
  /** true när klippet är mätt med measure.py. */
  measured: boolean;
  /** Mätningen (campaign/taste.py pick), eller saknas när klippet inte är mätt. */
  taste?: {
    length_s: number | null;
    first_cut_s: number | null;
    cuts_per_min: number | null;
    caption_words: number | null;
    caption_position: string | null;
    hook_text: boolean;
    has_face: boolean | null;
    words_per_min: number | null;
  } | null;
}

/** Smaken från de virala klippen (campaign/taste.py). */
export interface Taste {
  updated: string;
  profile: string;
  clip_ids: string[];
  numbers: {
    length_s: number | null;
    first_cut_s: number | null;
    cuts_per_min: number | null;
    caption_words: number | null;
    hook_text_share: number | null;
    payoff_s: number | null;
  };
  rules: string[];
  summary_en: string;
}

/** GET /campaign/profiles/{id}/taste, och svaret från smakens POST-vägar. Länk och analys svarar 202 med bara
 * taste, clips och running: true; GET visar sedan running och error tills jobbet är klart. */
export interface CampaignTaste {
  taste: Taste | null;
  clips: ViralClip[];
  /** Hela texten Claude får när den väljer klipp (taste_text). Saknas i 202-svaren. */
  text?: string;
  /** true medan en länk eller en analys körs i bakgrunden. */
  running?: boolean;
  /** Felet från det senaste bakgrundsjobbet, eller null. */
  error?: string | null;
  /** Det senaste efterlikna-jobbet i kampanjen, eller null. Saknas i 202-svaren från länk och analys. */
  efterlikna?: EfterliknaJob | null;
}

/** Ett exempel i smakfilen (campaign/taste.py _example): ett mycket visat klipp att lära av, utan titel. */
export interface TasteExample {
  id: string;
  source: ViralClip["source"];
  /** Plattformen ur länken, till exempel tiktok, youtube, twitch eller other. */
  platform: string;
  views: number | null;
  /** Orden i strömmen runt ögonblicket, eller tom. */
  transcript: string;
  length_s: number | null;
  hook_text: string | null;
  first_cut_s: number | null;
  payoff_s: number | null;
  /** Claudes korta varför, eller tom. */
  why: string;
}

/** GET /campaign/profiles/{id}/learning: vad appen har lärt sig och hur det går. */
export interface CampaignLearning {
  examples: TasteExample[];
  /** De senaste 8 veckorna, äldst först. week är veckans måndag (YYYY-MM-DD); yes_pct är null utan svar. */
  yes_rate_weeks: { week: string; yes: number; no: number; yes_pct: number | null }[];
  /** Antal nej per orsak, flest först. Other är en grupp. */
  reject_reasons: { reason: string; count: number }[];
  /** Kampanjens inlägg, nyast först. */
  views: {
    clip_id: number;
    title: string;
    platform: Platform;
    url: string;
    views: number | null;
    likes: number | null;
    created: string | null;
  }[];
  /** Återskapade toppklipp: gjorda, godkända och nekade. Saknas hos äldre servrar. */
  recreated?: { made: number; yes: number; rejected: number };
  /** Ny fas 4: kampanjens snabba vinnare. Saknas hos äldre servrar. */
  own_winners?: FastWinner[];
  /** Ny fas 4: vad vinnarna har gemensamt. Saknas hos äldre servrar. */
  winner_traits?: WinnerTraits;
  /** Förslag för inställningar du har satt själv. Saknas hos äldre servrar. */
  suggestions?: Suggestion[];
  /** Om viralpoängen stämmer med visningarna, för alla kampanjer ihop. rho, p och bands (lägst poäng först) finns
   * bara när n har nått needed. p är risken för slump, 0 till 1. Saknas hos äldre servrar. */
  score_check?: {
    state: "too_few" | "no_link" | "works" | "backwards";
    n: number;
    needed: number;
    /** Klipp med poäng vars inlägg är för nytt eller saknar visningar. */
    waiting: number;
    /** Klipp med moget inlägg men utan poäng. */
    unscored: number;
    rho: number | null;
    p: number | null;
    bands: { score_min: number; score_max: number; count: number; median_views: number; reached: number }[];
    clips: { clip_id: number; title: string; score: number; views: number }[];
  };
}

/** GET /campaign/profiles/{id}/winners: andra kampanjers toppklipp, flest visningar först. */
export interface OtherWinner {
  url: string;
  video_url: string | null;
  title: string;
  views: number | null;
  /** Kampanjens ref i scouten, till exempel brand/series. */
  campaign: string | null;
}

/** En inställning som appen själv ändrade i kampanjen efter ett mönster i de mätta klippen. */
export interface ProfileChange {
  id: number;
  /** Nyckeln i profilen, till exempel caption.hashtags. */
  key: string;
  old_value: unknown;
  new_value: unknown;
  why: string;
  at: string;
  undone_at: string | null;
  /** changed_by_you: du har ändrat värdet själv efter appen, så Ångra rör det inte. replaced: en nyare ändring av
   * samma nyckel gäller, så Ångra visas inte. */
  status: "active" | "undone" | "changed_by_you" | "replaced";
}

/** Appens ändringar, nyast först, och hur många klipp som är mätta av de som behövs för ett mönster. */
export interface ProfileChanges {
  progress: { measured: number; needed: number };
  changes: ProfileChange[];
}

export interface UndoChangeResult {
  status: "undone" | "changed_by_you";
  message: string;
}

/** Ett efterlikna-jobb: de mest visade virala momenten i en VOD görs om till egna klipp i ett viralt format. */
export interface EfterliknaJob {
  vod_id: string;
  /** Formatets namn, som filen i format/ utan .yaml. */
  format: string;
  /** Formatets titel, samma som i listan med format. */
  title: string;
  state: "running" | "done" | "error";
  /** Klipp som blev klara och väntar i Att granska. */
  made: number;
  /** Moment som inte gick att skära ur VOD:en. */
  uncut: number;
  /** Varför jobbet stannade, när state är error. Annars null. */
  error: string | null;
}

/** Ett viralt format att välja, från GET /campaign/profiles/{id}/formats. */
export interface FormatChoice {
  name: string;
  title: string;
  /** true när formatet kräver en rubrik som kampanjen inte tillåter. */
  blocked: boolean;
}

/** [x, y, bredd, höjd] i källbildens pixlar (1920x1080). */
export type Rect = [number, number, number, number];

/** Lägena som går att välja för en kampanj (PUT clip-layout). */
export type ClipLayoutMode = "stacked" | "zoom" | "square" | "fit" | "center" | "split";

export interface ReframeInfo {
  mode: string;
  split_ratio: number;
  webcam_rect: Rect | null;
  /** Kamerans positioner, den första förvald. Saknas hos äldre servrar; då gäller webcam_rect. */
  webcam_rects?: Rect[] | null;
  gameplay_rect: Rect | null;
  source_width: number;
  source_height: number;
  webcam_aspect: number;
  gameplay_aspect: number;
}

/** POST /campaign/profiles. Bara channel och streamer krävs. */
export interface CampaignProfileCreate {
  channel: string;
  streamer: string;
  campaign?: string;
  language?: string;
  clip_min_s?: number;
  clip_max_s?: number;
  on_screen_text?: string;
  text_position?: TextPosition;
  overlay_required?: boolean;
  overlay_mode?: OverlayMode;
  facecam_required?: boolean;
  must_include?: string[];
  hashtags?: string[];
  caption_template?: string;
  formats?: { name: string; description: string }[];
  cpm_usd?: number;
  min_views?: number;
  max_payout_per_clip_usd?: number;
  engagement_min_percent?: number;
}

/** GET /campaign/clips/{id}/edit. Tider i sekunder inne i råklippet. */
export interface ClipEditInfo {
  clip_id: number;
  title: string;
  /** Texten i bilden. "": titeln står där. Saknas hos äldre servrar. */
  headline?: string;
  /** null när råklippet saknas; då är editable false. */
  original: { duration_s: number; start_s: number | null; end_s: number | null; url: string } | null;
  trim: { in_s: number; out_s: number } | null;
  /** Kampanjens gränser för klipplängden. */
  min_s: number | null;
  max_s: number | null;
  editable: boolean;
  reason: string | null;
  /** Hastigheten för en egen video; klippets längd är (ut − in) / speed. 1.0 utan val. Saknas hos äldre servrar. */
  speed?: number;
  /** Orden i undertexten, tider i sekunder från råklippets start. Saknas hos äldre servrar. */
  /** style: hur undertexten bränns in. Saknas: box. */
  subtitles?: { editable: boolean; reason: string | null; words: CaptionWord[]; style?: "box" | "outline" };
}

/** Ett ord i undertexten. */
export interface CaptionWord {
  start: number;
  end: number;
  word: string;
}

/** Ungefärlig kostnad för en körning: Opper transkriberar, Claude väljer och granskar. */
export interface CostParts {
  transcription_usd: number;
  claude_usd: number;
  usd: number;
}

// --- Kampanjen som nav (kontrakt-chatt.md): material, chatten och träffarna. Eget block, så att sammanslagningar blir enkla. ---

/** Var chatten letar när Robin inte säger något: senaste materialet med transkript, eller allt. */
export type SearchScope = "latest" | "all";

// Läggs ihop med CampaignProfileDetail ovan. Saknas hos äldre servrar: latest.
export interface CampaignProfileDetail {
  search_default_scope?: SearchScope;
}

/** GET /campaign/profiles/{id}/material: kampanjens källor, nyast först. */
export interface MaterialItem {
  vod_id: string;
  title: string | null;
  /** twitch när vod_id är bara siffror, annars en egen video. */
  kind: "twitch" | "local";
  created: string | null;
  duration_s: number | null;
  has_video: boolean;
  has_transcript: boolean;
  /** Antal klipp i klipploggen från källan. */
  clips: number;
}

/** GET /campaign/profiles/{id}/chats. title: början på första meddelandet. */
export interface ChatSummary {
  id: number;
  title: string;
  created: string;
  updated: string;
  hits: number;
}

/** En sökning över 0,25 dollar väntar på {confirm: true}. */
export interface ChatConfirm {
  cost_usd: number;
  sources: string[];
  minutes: number;
}

export interface ChatMessage {
  role: "user" | "assistant";
  text: string;
  created: string;
  sources?: string[];
  cost_usd?: number | null;
  confirm?: ChatConfirm | null;
}

export interface ChatHit {
  id: number;
  vod_id: string;
  source_title: string | null;
  start_s: number;
  end_s: number;
  title: string;
  reason: string;
  /** 1–10. */
  grade: number;
  quote: string;
  status: "ny" | "vald" | "gjord";
  clip_id: number | null;
  problem: string | null;
  /** Förebilden som sökningen utgick från. Saknas hos äldre servrar. */
  model_url?: string | null;
}

/** GET /campaign/chats/{id}, och svaret på varje POST i chatten. */
export interface CampaignChat {
  id: number;
  profile: string;
  default_scope: SearchScope;
  messages: ChatMessage[];
  hits: ChatHit[];
}

// --- Ställ in, konton och egna videor (flode-kampanjer). Eget block, så att sammanslagningar blir enkla. ---

/** twitch: kampanjen klipper streams från en Twitch-kanal. local: bara egna videor, channel är tom. */
export type CampaignSource = "twitch" | "local";

// Läggs ihop med CampaignProfile ovan. Saknas hos äldre servrar.
export interface CampaignProfile {
  source?: CampaignSource;
  /** Det kampanjen tillåter. clip_min_s och clip_max_s är det appen klipper. */
  allowed_min_s?: number;
  allowed_max_s?: number;
  /** Nycklar som saknas. De står också i problems, men visas en gång överst. */
  key_problems: string[];
  /** Kampanjens läge i ord, utan nycklarna. Samma text som Kontroll under Inställningar. */
  state: string;
  facecam?: { required: boolean; camera: boolean; rects_set: boolean };
  /** Kampanjen i Bevakning som den lades in från. */
  scout_ref?: string | null;
}

/** Ett konto som kampanjen postar från. name är null när kontot inte är kopplat i appen. */
export interface CampaignAccountRef {
  id: string;
  name: string | null;
}

export type AccountPlatform = "tiktok" | "youtube_shorts";

// Läggs ihop med CampaignProfileDetail ovan. Saknas hos äldre servrar.
export interface CampaignProfileDetail {
  material?: { allowed: string | null; banned: string[] };
  platforms?: Platform[];
  /** Tom lista: alla kopplade konton på plattformen får posta. */
  accounts?: Record<AccountPlatform, CampaignAccountRef[]>;
  posting?: { max_per_day: number; min_gap_minutes: number };
  engagement?: { views_up_to: number | null; min: number }[];
  /** Varför chatten inte kan fråga Claude, eller null. */
  chat_problem?: string | null;
}

/** GET /campaign/accounts: kopplade konton med namn och kampanjerna som har valt dem. */
export interface ConnectedAccount {
  id: string;
  name: string;
  connected: boolean;
  used_by: { name: string; streamer: string }[];
}
export type ConnectedAccounts = Record<AccountPlatform, ConnectedAccount[]>;

/** PUT /campaign/profiles/{id}/settings. Fält som inte skickas rörs inte. */
export interface CampaignSettingsBody {
  streamer?: string;
  campaign?: string;
  language?: string;
  links?: { content_rewards: string | null; analytics_form: string | null };
  caption_template?: string;
  hashtags?: string[];
  must_include?: string[];
  on_screen_text?: string;
  text_position?: TextPosition;
  hook_style?: HookStyle;
  allowed_min_s?: number;
  allowed_max_s?: number;
  clip_min_s?: number;
  clip_max_s?: number;
  cpm_usd?: number | null;
  min_views?: number | null;
  max_payout_per_clip_usd?: number | null;
  formats?: { id?: string; name: string; description: string }[];
  platforms?: Platform[];
  accounts?: Partial<Record<AccountPlatform, string[]>>;
  frames?: number;
  music?: MusicMode;
  music_mood?: string;
  effects?: EffectsMode;
}

/** Editorns musik per kampanj (fas 5): av, automatiskt spår eller förbjuden. */
export type MusicMode = "off" | "auto" | "forbidden";
/** Effekter på nya klipp: av, bara de starkaste ögonblicken eller hela klippet (auto). Saknas: off. */
export type EffectsMode = "off" | "moments" | "auto";

// Läggs ihop med CampaignProfileDetail ovan. Fas 5: bildrutor i urvalet och musiken i editorn.
export interface CampaignProfileDetail {
  frames?: number;
  music?: MusicMode;
  music_mood?: string;
  effects?: EffectsMode;
}

// Läggs ihop med CampaignProfileCreate ovan.
export interface CampaignProfileCreate {
  source?: CampaignSource;
  /** Kampanjens id när källan är egna videor. */
  name?: string;
  content_rewards_url?: string;
  analytics_form_url?: string;
  platforms?: Platform[];
  scout_ref?: string;
  /** Kampanjens genre. null eller saknas: bara de gemensamma reglerna. */
  genre?: Genre | null;
}

// Läggs ihop med SetupCheck ovan: länken till stället där raden rättas.
export interface SetupCheck {
  href?: string;
}

// Läggs ihop med TikTokStatus och YouTubeStatus ovan: adressen som servern använder.
export interface TikTokStatus {
  redirect_uri?: string;
}
export interface YouTubeStatus {
  redirect_uri?: string;
}

// Läggs ihop med MaterialItem ovan: senaste projektet med källan. Saknas hos äldre servrar.
export interface MaterialItem {
  run_id?: number;
}

// --- Hem, Projekt och Egna videor (flode-hem). Fält som äldre servrar saknar, därför valfria. ---

export interface CampaignRunInfo {
  /** Bilden från projektets första klipp, för projekt utan Twitch-bild (egna filer). */
  poster_url?: string | null;
  /** Robin avbröt hämtningen av klipp. */
  cancelled?: boolean;
  /** Projektet hämtar klipp i servern just nu, och det går att avbryta. */
  cancellable?: boolean;
}

export interface CampaignRunDetail {
  /** Snabbläget: signalerna väljer klippen, utan Claude. */
  fast?: boolean;
  /** Läget. Äldre servrar saknar det, och då är det "klipp". */
  mode?: RunMode;
  /** Antal ögonblick i körningen. */
  moments?: number;
  /** Sökfrågan i läget "sok", annars null. */
  query?: string | null;
}

// --- Ögonblickslistan (fas 1). ---

export type MomentStatus = "ny" | "vald" | "klippt" | "avfardad";

/** Ett ögonblick som Claude valde. Tiderna är sekunder i hela VOD:en. */
export interface Moment {
  id: number;
  run_id: number;
  vod_id: string;
  start_s: number;
  end_s: number;
  /** Claudes poäng 0-100. */
  score: number;
  /** Andel per signal 0-1, till exempel {"chatt": 0.3, "twitch_clip": 0.7}. */
  signals: Record<string, number>;
  /** Claudes delbetyg 0-25 var, eller null. */
  subscores: ClipSubscores | null;
  title: string;
  reason: string;
  /** En rad ur transkriptet. */
  quote: string;
  source: "auto" | "sok" | "manuell";
  status: MomentStatus;
  clip_id: number | null;
  /** Klippets status i klipploggen, så att länken går till rätt flik i kön. null utan klipp. */
  clip_status: CampaignStatus | null;
  /** Varför klippet inte blev av. */
  problem: string | null;
  /** VOD-filen finns kvar, så förhandsvisningen går. */
  has_video: boolean;
  /** Kort text per signal, till exempel "chat ×4". Saknas i gamla svar. */
  why?: string[];
}

/** POST /campaign/runs/{id}/moments/search. moments är träffarna i rankad ordning. */
export interface MomentSearch {
  query: string;
  terms: string[];
  moments: Moment[];
  /** Antal nya ögonblick i listan. */
  added: number;
  /** Andra frågor att prova, när sökningen gav få eller inga träffar. */
  alternatives: string[];
  /** false när AI-rankningen hoppades över och textsökets ordning gäller. */
  ranked: boolean;
}

// --- Genre och viral-grunden (fas 2). ---

export type Genre = "fps" | "gta" | "prat" | "irl";

export interface GenreRule {
  text: string;
  /** Måtten som regeln bygger på. */
  based_on: string[];
}

/** GET /campaign/genres/{genre}. rules är tom före needed mätta klipp. */
export interface GenreStatus {
  genre: Genre;
  label: string;
  measured: number;
  needed: number;
  rules: GenreRule[];
  updated: string | null;
}

/** Grunden som lärorundan gav: genrens regler när kampanjen har få egna mätta klipp. */
export interface GenreBase {
  genre: Genre;
  label: string;
  rules: GenreRule[];
}

export interface CampaignProfileDetail {
  genre?: Genre | null;
}
export interface CampaignSettingsBody {
  genre?: Genre | null;
}
/** GET /campaign/profiles/{id}/changes: lärorundans grund. Saknas hos äldre servrar. */
export interface ProfileChanges {
  base?: GenreBase | null;
}

/** GET /campaign/runs/{id}/moments. */
export interface RunMoments {
  run_id: number;
  vod_id: string;
  game: string | null;
  mode: RunMode;
  /** Kampanjens namn, null utan kampanj. */
  profile: string | null;
  moments: Moment[];
  /** true medan körningen pågår: listan fylls på och går bara att läsa. Saknas hos äldre servrar. */
  running?: boolean;
}

export interface VodInfo {
  /** Kampanjer i snabbläget: ingen Claude-kostnad och inget fält Leta efter. */
  fast_campaigns?: string[];
}

export interface StreamInfo {
  /** Robin avbröt streamens senaste projekt. Kortet säger då Avbruten, inte Misslyckades. */
  run_cancelled?: boolean;
}

export interface UploadOptions {
  /** Kampanjens regel för material, till exempel att bara streamerns egna streams får användas. */
  source_allowed?: string | null;
}

// --- Klippen: menyn, flikarna och Publicera (flode-klippen) ---

export interface ScheduledPost {
  /** TikTok utan direktpostning: appen påminner på Macen och Robin postar själv. Saknas hos äldre servrar. */
  reminder?: boolean;
}

// --- Ta bort VOD-filen på ett projekt (projekt-ta-bort) ---

export interface CampaignRunInfo {
  /** Byte som Ta bort VOD-filen frigör. null när filen redan är borttagen eller saknas. */
  vod_bytes?: number | null;
}

/** DELETE /campaign/runs/{id}/vod */
export interface FreedSpace {
  freed_bytes: number;
  freed_gb: number;
}

// --- Ett projekt per kampanj för egna filer och uppladdningar (egna-videor-preview) ---

/** En egen fil i ett projekt: filens senaste körning. Kör igen och Ta bort VOD-filen går med run_id. */
export interface ProjectFile {
  run_id: number;
  vod_id: string;
  title: string | null;
  status: RunStatus;
  stage: string | null;
  pct: number | null;
  error: string | null;
  duration_s: number | null;
  vod_bytes: number | null;
  created: string | null;
}

/** GET /campaign/projects och /campaign/projects/{id}: kampanjens enda projekt för egna filer. */
export interface CampaignProject {
  id: number;
  profile: string;
  streamer: string;
  title: string;
  created: string | null;
  updated: string | null;
  /** En fil körs eller väntar på att köras. */
  active: boolean;
  pct: number | null;
  poster_url: string | null;
  /** Klippen i projektet, också uppladdningarna. */
  clip_counts: Partial<Record<CampaignStatus, number>>;
  files: ProjectFile[];
}

// --- Ljud i Egna videor: behåll, tyst eller musik (egna-videor-ljud) ---

/** En musikfil i kampanjens mapp musik/<kampanj>/: en ljudfil eller en video. */
export interface MusicFile {
  file: string;
  duration_s: number;
}

export interface UploadOptions {
  /** Kampanjens musik. Saknas hos äldre servrar. */
  music?: MusicFile[];
  /** Kampanjens regler om ljud, till exempel att originalljudet ska höras. Saknas hos äldre servrar. */
  audio_rules?: string[];
}

export interface ClipEditInfo {
  /** Så mycket längre klippet blir än (ut − in) / speed: 0 eller 0,1 s. Saknas hos äldre servrar. */
  length_extra_s?: number;
  /** Receptet i editorn (klippdata/recept/<id>.json). null: klippet har inget recept. Saknas hos äldre servrar. */
  recipe?: Recipe | null;
  /** Regelpanelen när receptet finns. */
  check?: RuleCheck;
  /** Gula råd på engelska. De stoppar aldrig Done. Saknas hos äldre servrar. */
  advice?: string[];
  /** false: kampanjen har ingen hook_text, så rubriken ritas inte i bilden. Saknas hos äldre servrar. */
  headline_shown?: boolean;
}

// --- Videolänk var som helst, inte bara Twitch (valfri-lank) ---

/** GET /campaign/link?url=: fakta om en video från en länk innan körningen. */
export interface LinkInfo {
  /** "link_<hash>": samma länk ger samma id, och samma projekt. */
  vod_id: string;
  url: string;
  title: string;
  channel_name: string;
  /** Sidan, till exempel YouTube. */
  site: string;
  duration_s: number;
  thumbnail_url: string | null;
  live: boolean;
  downloaded: boolean;
  estimate: VodInfo["estimate"];
  /** Kampanjer som passar. Sist alltid "_ingen", General. */
  campaigns: string[];
  fast_campaigns: string[];
  problems: string[];
}

/** Ny fas 4. GET /campaign/fast-winners: ett eget inlägg som gick minst dubbelt så fort som kampanjens median. */
export interface FastWinner {
  clip_id: number;
  profile: string;
  title: string | null;
  account: string | null;
  platform: string;
  url: string | null;
  /** Farten delad med kampanjens median. */
  ratio: number;
  speed: number;
  at: string;
  /** Antal varianter av klippet. */
  variants: number;
}

/** Ny fas 4. Andel vinnare per egenskap. traits är tom när n < needed. */
export interface WinnerTraits {
  n: number;
  needed: number;
  /** share: winners/total som 0-1. */
  traits: { feature: string; value: string; winners: number; total: number; share: number }[];
}

// --- Receptboken (kontraktet i receptboken-kontrakt.md). Recipe och lib/recipe.ts är editorns, därav Book-prefixet. ---

export type BookPartName = "hook" | "setup" | "tension" | "payoff";

export interface BookPart {
  part: BookPartName;
  start: number;
  end: number;
  what: string;
}

export interface BookSource {
  url: string | null;
  filename: string | null;
  title: string;
  platform: "tiktok" | "youtube" | "instagram" | "file";
  duration_s: number;
  views: number | null;
  views_per_day: number | null;
  outlier: number | null;
  /** Antal miniatyrer, 0 till 3. */
  thumbs: number;
}

/** Ett klipp. När det inte gick att analysera finns bara source och error. */
export interface BookClip {
  source: BookSource;
  error: string | null;
  hook?: { visual: string; audio: string; text: string };
  moment_type?: string;
  arc?: string;
  parts?: BookPart[];
  length_s?: number;
  cuts_per_min?: number;
  first_cut_s?: number | null;
  text_on_screen?: { start: number; end: number; text: string }[];
  caption_style?: string;
  music?: boolean;
  music_mood?: string;
  cold_open?: boolean;
  /** True när appens transkribering inte gav något tal på grund av ett fel. Saknas i gamla rader. */
  speech_missing?: boolean;
}

export interface BookConcept {
  // Backend lovar list[str], men gamla rader kan ha en sträng.
  common: string[] | string;
  varies: string[] | string;
  why_popular: string;
}

export interface BookRecipe {
  id: number;
  created_at: string;
  profile: string | null;
  streamer: string | null;
  genre: Genre | null;
  title: string;
  status: "running" | "done" | "failed";
  step: string | null;
  error: string | null;
  clips: BookClip[];
  concept: BookConcept | null;
  cost_usd: number;
}

/** En Claude Code-session som sköter en kampanj, ur GET /campaign/sessions. Bara fälten som webben använder. */
export interface CampaignSession {
  id: number;
  /** Kampanjens namn. */
  title: string;
  /** Claude-sessionens namn. */
  name: string;
  /** Den godkända ramen för betalda API-anrop. */
  budget_usd: number;
  /** Ramen som sessionen föreslår och som väntar på Approve. */
  budget_wanted_usd: number | null;
  closed_at: string | null;
}

/** GET /campaign/receptbok. */
export interface BookList {
  running: boolean;
  recipes: BookRecipe[];
}
