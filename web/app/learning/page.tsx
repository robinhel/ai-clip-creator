import type { Metadata } from "next";
import { CampaignDetailClient } from "@/components/CampaignDetailClient";
import { GeneralLearning } from "@/components/GeneralLearning";
import { NO_CAMPAIGN } from "@/lib/campaignName";
import { getSelectedCampaign } from "@/lib/selectedCampaign.server";

export const metadata: Metadata = { title: "Learning · Clips" };

type Props = { searchParams: Promise<{ kampanj?: string | string[] }> };

/** ?kampanj=<id> visar en kampanj som är av, utan att välja den. */
export default async function LearningPage({ searchParams }: Props) {
  const { kampanj } = await searchParams;
  const id = await getSelectedCampaign(typeof kampanj === "string" ? kampanj : undefined);
  if (id === NO_CAMPAIGN) return <GeneralLearning />;
  return <CampaignDetailClient key={id} id={id} section="smak" />;
}
