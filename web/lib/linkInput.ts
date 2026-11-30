import { parseTwitchLink } from "./twitchLink";

/**
 * Det som står i fältet på Hem. En Twitch-VOD ger vodId (och startS från ?t=), som förut.
 * En annan http(s)-länk ger url: en video var som helst, till exempel YouTube eller en mp4-fil.
 * Allt annat ger bara null.
 */
export interface LinkInput {
  vodId: string | null;
  startS: number | null;
  url: string | null;
}

export function parseLinkInput(text: string): LinkInput {
  const twitch = parseTwitchLink(text);
  if (twitch.vodId) return { ...twitch, url: null };
  const value = text.trim();
  let parsed: URL;
  try {
    parsed = new URL(value);
  } catch {
    return { vodId: null, startS: null, url: null };
  }
  const web = (parsed.protocol === "http:" || parsed.protocol === "https:") && parsed.hostname.includes(".");
  return { vodId: null, startS: null, url: web ? value : null };
}
