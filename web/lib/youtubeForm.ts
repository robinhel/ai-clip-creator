import type { YouTubePrivacy, YouTubeSendBody } from "./types";

/** Serverns text ersätter förvalet bara när fältet är orört och servern har en text. */
export const serverText = (current: string, initial: string, server: string) => (current === initial && server ? server : current);

/** Inget made_for_kids (servern skickar alltid nej) och inga taggar (servern tar klippets). */
export function youtubeBody(f: { channelId: string; title: string; description: string; privacy: YouTubePrivacy; notify: boolean }): YouTubeSendBody {
  return { channel_id: f.channelId, title: f.title.trim(), description: f.description, privacy: f.privacy, notify_subscribers: f.notify };
}
