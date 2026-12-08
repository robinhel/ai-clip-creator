// Bara för servern: läser cookien med next/headers. Paketet server-only finns inte, så skydden är bara den här raden.
import { cache } from "react";
import { cookies } from "next/headers";
import type { CampaignProfile } from "./types";
import { DEMO, demoFetch } from "./demo";
import { CAMPAIGN_COOKIE, pickCampaign, type CampaignChoice } from "./selectedCampaign";

// Samma bas och nyckel som proxyn i app/api/[...path]/route.ts.
const API_BASE = process.env.API_BASE ?? process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:8000";

/** Alla kampanjer från servern, en gång per sidvisning. null om servern inte svarar. */
export const getProfiles = cache(async (): Promise<CampaignProfile[] | null> => {
  if (DEMO) return demoFetch<CampaignProfile[]>("/campaign/profiles").catch(() => null);
  try {
    const res = await fetch(`${API_BASE}/campaign/profiles`, {
      cache: "no-store",
      headers: process.env.API_KEY ? { "x-api-key": process.env.API_KEY } : undefined,
    });
    return res.ok ? ((await res.json()) as CampaignProfile[]) : null;
  } catch {
    return null;
  }
});

/** Om General är på (PUT /campaign/general/active). Svarar servern inte räknas General som på. */
export const getGeneralOn = cache(async (): Promise<boolean> => {
  type General = { active?: boolean };
  const read: Promise<General> = DEMO
    ? demoFetch<General>("/campaign/general/settings")
    : fetch(`${API_BASE}/campaign/general/settings`, {
        cache: "no-store",
        headers: process.env.API_KEY ? { "x-api-key": process.env.API_KEY } : undefined,
      }).then((res) => (res.ok ? (res.json() as Promise<General>) : {}));
  return read.then((s) => s.active !== false).catch(() => true);
});

/**
 * Den valda kampanjen eller General ("_ingen"). Är cookiens kampanj inte igång, är General av, eller saknas cookien:
 * den första som är igång, annars General.
 * asked (?kampanj=<id>) visar en kampanj som finns och inte är arkiverad, även om den är av, utan att ändra cookien.
 */
export async function getSelectedCampaign(asked?: string): Promise<string> {
  const [jar, profiles, generalOn] = await Promise.all([cookies(), getProfiles(), getGeneralOn()]);
  const shown = (profiles as CampaignChoice[] | null)?.find((p) => p.name === asked && !p.archived);
  if (shown) return shown.name;
  const cookie = jar.get(CAMPAIGN_COOKIE)?.value;
  return pickCampaign(profiles ?? [], cookie, generalOn);
}
