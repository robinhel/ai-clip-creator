import type { Metadata } from "next";
import { CampaignDetailClient } from "@/components/CampaignDetailClient";
import { NoCampaign } from "@/components/CampaignSwitcher";
import { getSelectedCampaign } from "@/lib/selectedCampaign.server";

export const metadata: Metadata = { title: "Material · Clips" };

type Props = { searchParams: Promise<{ kampanj?: string | string[] }> };

/** ?kampanj=<id> visar en kampanj som är av, utan att välja den. */
export default async function MaterialPage({ searchParams }: Props) {
  const { kampanj } = await searchParams;
  const id = await getSelectedCampaign(typeof kampanj === "string" ? kampanj : undefined);
  if (!id) return <main className="w-full max-w-[1180px] px-6 py-9 md:px-11"><NoCampaign /></main>;
  return <CampaignDetailClient key={id} id={id} section="material" />;
}
