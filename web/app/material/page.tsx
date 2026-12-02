import type { Metadata } from "next";
import { CampaignDetailClient } from "@/components/CampaignDetailClient";
import { NoCampaign } from "@/components/CampaignSwitcher";
import { getSelectedCampaign } from "@/lib/selectedCampaign.server";

export const metadata: Metadata = { title: "Material · Clips" };

export default async function MaterialPage() {
  const id = await getSelectedCampaign();
  if (!id) return <main className="w-full max-w-[1180px] px-6 py-9 md:px-11"><NoCampaign /></main>;
  return <CampaignDetailClient key={id} id={id} section="material" />;
}
