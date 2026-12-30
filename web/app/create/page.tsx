import type { Metadata } from "next";
import { CostFrameCard } from "@/components/CostFrameCard";
import { CampaignDetailClient } from "@/components/CampaignDetailClient";
import { getSelectedCampaign } from "@/lib/selectedCampaign.server";

export const metadata: Metadata = { title: "Create clips" };

type Props = { searchParams: Promise<{ chatt?: string | string[] }> };

export default async function CreatePage({ searchParams }: Props) {
  const [id, { chatt }] = await Promise.all([getSelectedCampaign(), searchParams]);
  const chat = Number(typeof chatt === "string" ? chatt : undefined);
  return (
    <>
      {/* Startsidan leder hit i General och när ingen kampanj är igång, och en ny kampanj väntar på sin ram just då. */}
      <CostFrameCard />
      <CampaignDetailClient key={id} id={id} section="skapa" chat={Number.isInteger(chat) && chat > 0 ? chat : undefined} />
    </>
  );
}
