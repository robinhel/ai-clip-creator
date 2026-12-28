import type { TikTokUpload } from "./types";

/** TikTok kräver att användaren får veta detta. Samma ord som DIRECT_MESSAGE i campaign/tiktok.py. */
export const TIKTOK_WAIT = "It can take a few minutes before it shows on the profile.";

export function tiktokUploadText(upload: Pick<TikTokUpload, "mode" | "status" | "error" | "display_name" | "post_url">): string {
  if (upload.mode === "direct") {
    if (upload.status === "processing") return `TikTok is publishing the clip. ${TIKTOK_WAIT}`;
    if (upload.status === "published")
      return upload.post_url ? "Published on TikTok" : "Published as private (Only me). The post has no link.";
  }
  if (upload.status === "uploaded") return upload.display_name ? `Draft in the inbox of ${upload.display_name}` : "Draft in the TikTok inbox";
  if (upload.status === "uploading") return "Uploading to TikTok";
  if (upload.status === "failed") return `Failed: ${upload.error ?? "unknown error"}`;
  return `TikTok: ${upload.status}`;
}
