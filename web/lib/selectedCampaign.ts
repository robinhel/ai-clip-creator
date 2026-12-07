// Den valda kampanjen (beslut 9-11, 17 och 27): id i cookien "kampanj". Klienten skriver den, servern läser den.
// General har id:t "_ingen" och är alltid ett giltigt val.
import { NO_CAMPAIGN } from "./campaignName";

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

/**
 * Cookiens val om det är General (och General är på) eller en kampanj som är igång, annars den första som är igång,
 * annars General. General visas också när den är av, om ingen kampanj är igång (beslut 9).
 */
export function pickCampaign(profiles: CampaignChoice[], cookie: string | null | undefined, generalOn = true): string {
  if (cookie === NO_CAMPAIGN && generalOn) return NO_CAMPAIGN;
  const running = runningCampaigns(profiles);
  return running.find((p) => p.name === cookie)?.name ?? running[0]?.name ?? NO_CAMPAIGN;
}

/** General i listan under "Working in": när den är på, eller när ingen kampanj är igång (beslut 9). */
export const showGeneral = (generalOn: boolean, running: number): boolean => generalOn || running === 0;

// Sidorna som finns i General (beslut 24). De andra leder till /create.
const GENERAL_PAGES = ["/create", "/queue", "/learning"];

/** Menyn för det valda: i General bara Create clips, Clips och Learning. */
export function menuFor<T extends { href: string }>(links: T[], selected: string): T[] {
  return selected === NO_CAMPAIGN ? links.filter((l) => GENERAL_PAGES.includes(l.href)) : links;
}

// Underdelarna i Campaign setup, som de gamla länkarna skriver dem (?tab=facecam eller ?del=facecam).
const SETUP_PARTS = ["oversikt", "overlay", "facecam", "profil"];

/**
 * Den nya sidan för en gammal länk /campaigns/<id>?tab=...: skapa till /create, klipp till /queue,
 * exempel och material till /material, smak till /learning, installningar till /setup. Utan flik: Overview.
 */
export function oldCampaignLink(query: URLSearchParams): string {
  const tab = query.get("tab") ?? "";
  const del = query.get("del") ?? "";
  const keep = (names: string[], extra: Record<string, string> = {}) => {
    const out = new URLSearchParams(extra);
    for (const name of names) {
      const value = query.get(name);
      if (value) out.set(name, value);
    }
    const text = out.toString();
    return text ? `?${text}` : "";
  };
  const setup = (part: string) =>
    `/setup${keep(["skapad", "varning"], SETUP_PARTS.includes(part) ? { del: part } : {})}`;

  if (tab === "skapa" || (!tab && query.has("chatt"))) return `/create${keep(["chatt"])}`;
  if (tab === "klipp") return "/queue";
  if (tab === "exempel" || tab === "material" || (!tab && del === "exempel")) return "/material";
  if (tab === "smak") return "/learning";
  if (tab === "installningar") return setup(del);
  if (SETUP_PARTS.includes(tab)) return setup(tab);
  if (SETUP_PARTS.includes(del) || query.get("skapad") === "1") return setup(del);
  return "/";
}
