import type { Metadata } from "next";
import { CampaignsClient, type CampaignsTab } from "@/components/CampaignsClient";

export const metadata: Metadata = { title: "Campaigns · Clips" };

type Props = { searchParams: Promise<{ flik?: string | string[] }> };

/** ?flik=nya öppnar Nya kampanjer, det som förut var Bevakning. ?flik=arkiv öppnar Arkiv. */
export default async function CampaignsPage({ searchParams }: Props) {
  const { flik } = await searchParams;
  const tab: CampaignsTab = flik === "nya" || flik === "arkiv" ? flik : "mina";
  return <CampaignsClient tab={tab} />;
}
