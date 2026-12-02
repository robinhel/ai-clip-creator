import type { Metadata } from "next";
import { CampaignDetailClient } from "@/components/CampaignDetailClient";
import { NoCampaign } from "@/components/CampaignSwitcher";
import { getSelectedCampaign } from "@/lib/selectedCampaign.server";

export const metadata: Metadata = { title: "Create clips · Clips" };

type Props = { searchParams: Promise<{ chatt?: string | string[] }> };

export default async function CreatePage({ searchParams }: Props) {
  const [id, { chatt }] = await Promise.all([getSelectedCampaign(), searchParams]);
  if (!id) return <main className="w-full max-w-[1180px] px-6 py-9 md:px-11"><NoCampaign /></main>;
  const chat = Number(typeof chatt === "string" ? chatt : undefined);
  return <CampaignDetailClient key={id} id={id} section="skapa" chat={Number.isInteger(chat) && chat > 0 ? chat : undefined} />;
}
