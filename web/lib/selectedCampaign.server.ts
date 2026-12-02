// Bara för servern: läser cookien med next/headers. Paketet server-only finns inte, så skydden är bara den här raden.
import { cookies } from "next/headers";
import type { CampaignProfile } from "./types";
import { DEMO, demoFetch } from "./demo";
import { CAMPAIGN_COOKIE, pickCampaign } from "./selectedCampaign";

// Samma bas och nyckel som proxyn i app/api/[...path]/route.ts.
const API_BASE = process.env.API_BASE ?? process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:8000";

/** Alla kampanjer från servern. [] om servern inte svarar. */
export async function getProfiles(): Promise<CampaignProfile[]> {
  if (DEMO) return demoFetch<CampaignProfile[]>("/campaign/profiles").catch(() => []);
  try {
    const res = await fetch(`${API_BASE}/campaign/profiles`, {
      cache: "no-store",
      headers: process.env.API_KEY ? { "x-api-key": process.env.API_KEY } : undefined,
    });
    return res.ok ? ((await res.json()) as CampaignProfile[]) : [];
  } catch {
    return [];
  }
}

/** Den valda kampanjen. Är cookiens kampanj inte igång, eller saknas cookien: den första som är igång. Ingen igång: null. */
export async function getSelectedCampaign(): Promise<string | null> {
  const [jar, profiles] = await Promise.all([cookies(), getProfiles()]);
  const cookie = jar.get(CAMPAIGN_COOKIE)?.value;
  return pickCampaign(profiles, cookie ? decodeURIComponent(cookie) : null);
}
