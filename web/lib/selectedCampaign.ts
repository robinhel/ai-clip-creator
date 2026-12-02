// Den valda kampanjen (beslut 9-11 och 17): id i cookien "kampanj". Klienten skriver den, servern läser den.

export const CAMPAIGN_COOKIE = "kampanj";

/** Skriver cookien i ett år, för hela appen. */
export function setSelectedCampaign(id: string): void {
  document.cookie = `${CAMPAIGN_COOKIE}=${encodeURIComponent(id)}; path=/; max-age=${60 * 60 * 24 * 365}; samesite=lax`;
}

/** Det som behövs av en kampanj för att välja. archived saknas tills servern har fältet: räknas som false. */
export interface CampaignChoice {
  name: string;
  active: boolean;
  archived?: boolean;
}

/** Kampanjer som går att välja: igång och inte arkiverade, i serverns ordning. */
export function runningCampaigns<T extends CampaignChoice>(profiles: T[]): T[] {
  return profiles.filter((p) => p.active && !p.archived);
}

/** Cookiens kampanj om den är igång, annars den första som är igång. Ingen igång: null. */
export function pickCampaign(profiles: CampaignChoice[], cookie: string | null | undefined): string | null {
  const running = runningCampaigns(profiles);
  return running.find((p) => p.name === cookie)?.name ?? running[0]?.name ?? null;
}
