import type { CampaignClip } from "./types";

/** Ett klipp före och efter en läsning av listan. */
export interface StatusChange {
  prev: CampaignClip;
  next: CampaignClip;
}

/** Klippen som har gått från Godkänd till Postad mellan två läsningar av listan. Så ser det ut när servern själv har
 * sparat inlägget efter en uppladdning. Första läsningen (prev null) ger inga, och samma lista en gång till ger inga. */
export function newlyPosted(prev: CampaignClip[] | null, next: CampaignClip[] | null): StatusChange[] {
  if (!prev || !next) return [];
  const approved = new Map(prev.filter((clip) => clip.status === "godkand").map((clip) => [clip.id, clip]));
  return next.flatMap((clip) => {
    const before = approved.get(clip.id);
    return before && clip.status === "postad" ? [{ prev: before, next: clip }] : [];
  });
}
