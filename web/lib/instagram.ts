import type { InstagramAccount, InstagramLimit, InstagramStatus, InstagramUpload } from "./types";
import { serverTime } from "./utils";

/** Längsta caption på Instagram. */
export const CAPTION_MAX = 2200;
const DAY_MS = 24 * 60 * 60 * 1000;
/** Så många dagar före utgången som kortet varnar. */
const SOON_DAYS = 7;

const date = new Intl.DateTimeFormat("en-US", { timeZone: "Europe/Stockholm", day: "numeric", month: "short", year: "numeric" });

/** Kontots namn i listor och val: @username, annars namnet. */
export const instagramName = (a: Pick<InstagramAccount, "username" | "name">) =>
  a.username ? `@${a.username}` : (a.name ?? "Instagram account");

/** Kontot är kopplat och inloggningen gäller. */
export const loggedIn = (a: Pick<InstagramAccount, "connected" | "needs_login">) => a.connected && !a.needs_login;

/** Kontona som går att posta på: kopplade och med giltig inloggning. */
export const usableAccounts = (status: InstagramStatus | null) => status?.accounts.filter(loggedIn) ?? [];

/** Varför det inte går att ladda upp: none när inget konto är kopplat, expired när kontona är kopplade men alla måste
 * logga in igen. null: minst ett konto går att posta på. */
export function uploadBlock(status: InstagramStatus): "none" | "expired" | null {
  if (usableAccounts(status).length > 0) return null;
  return status.accounts.length > 0 ? "expired" : "none";
}

/** Uppladdningen är på väg: servern väntar på Instagram och publicerar sedan själv. */
export const instagramBusy = (upload: Pick<InstagramUpload, "status"> | null) =>
  upload?.status === "uploading" || upload?.status === "processing";

export function instagramUploadText(upload: Pick<InstagramUpload, "status" | "error">): string {
  if (upload.status === "published") return "Published on Instagram.";
  if (upload.status === "failed") return `Failed: ${upload.error ?? "unknown error"}`;
  if (upload.status === "uploading") return "Uploading…";
  return "Instagram is processing the video.";
}

/** Tecken som Instagram räknar dem: en emoji är ett tecken. */
export const captionLength = (text: string) => Array.from(text).length;

/** Varför captionen inte går att posta, eller null. */
export function captionReason(caption: string): string | null {
  if (!caption.trim()) return "Enter a caption.";
  return captionLength(caption) > CAPTION_MAX ? `The caption can be at most ${CAPTION_MAX} characters.` : null;
}

/** Kvoten som text. full: kontot har inga inlägg kvar det här dygnet. */
export function limitText(limit: Pick<InstagramLimit, "quota_usage" | "quota_total">): { text: string; full: boolean } {
  return {
    text: `${limit.quota_usage} of ${limit.quota_total} posts used in the last 24 hours`,
    full: limit.quota_usage >= limit.quota_total,
  };
}

/** När inloggningen går ut. soon: inom en vecka, eller redan passerat. null utan tid. */
export function loginExpiry(expiresAt: string | null, now: number): { text: string; soon: boolean } | null {
  if (!expiresAt) return null;
  const at = serverTime(expiresAt);
  if (Number.isNaN(at)) return null;
  if (at <= now) return { text: "The login has expired", soon: true };
  return { text: `Login expires ${date.format(at)}`, soon: at - now < SOON_DAYS * DAY_MS };
}
