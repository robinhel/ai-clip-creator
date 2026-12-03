import type { Metadata } from "next";
import { CampaignDetailClient } from "@/components/CampaignDetailClient";
import { redirect } from "next/navigation";
import { NO_CAMPAIGN } from "@/lib/campaignName";
import { getSelectedCampaign } from "@/lib/selectedCampaign.server";

export const metadata: Metadata = { title: "Material · Clips" };

type Props = { searchParams: Promise<{ kampanj?: string | string[] }> };

/** ?kampanj=<id> visar en kampanj som är av, utan att välja den. */
export default async function MaterialPage({ searchParams }: Props) {
  const { kampanj } = await searchParams;
  const id = await getSelectedCampaign(typeof kampanj === "string" ? kampanj : undefined);
  // General har ingen Overview, Material eller Campaign setup (beslut 24).
  if (id === NO_CAMPAIGN) redirect("/create");
  return <CampaignDetailClient key={id} id={id} section="material" />;
}
