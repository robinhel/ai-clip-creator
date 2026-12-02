import type { Metadata } from "next";
import { CampaignDetailClient } from "@/components/CampaignDetailClient";
import { redirect } from "next/navigation";
import { NO_CAMPAIGN } from "@/lib/campaignName";
import { getSelectedCampaign } from "@/lib/selectedCampaign.server";

export const metadata: Metadata = { title: "Campaign setup · Clips" };

type Query = string | string[] | undefined;
type Props = { searchParams: Promise<{ del?: Query; skapad?: Query; varning?: Query; kampanj?: Query }> };

const one = (value: Query) => (typeof value === "string" ? value : undefined);

/** ?kampanj=<id> visar en kampanj som är av, utan att välja den. */
export default async function SetupPage({ searchParams }: Props) {
  const { del, skapad, varning, kampanj } = await searchParams;
  const id = await getSelectedCampaign(one(kampanj));
  // General har ingen Overview, Material eller Campaign setup (beslut 24).
  if (id === NO_CAMPAIGN) redirect("/create");
  return (
    <CampaignDetailClient
      key={id}
      id={id}
      section="installningar"
      part={one(del)}
      created={one(skapad) === "1"}
      twitchWarning={one(varning) === "twitch"}
    />
  );
}
