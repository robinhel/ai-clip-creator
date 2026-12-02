import type { Metadata } from "next";
import { CampaignDetailClient } from "@/components/CampaignDetailClient";
import { NoCampaign } from "@/components/CampaignSwitcher";
import { getSelectedCampaign } from "@/lib/selectedCampaign.server";

export const metadata: Metadata = { title: "Campaign setup · Clips" };

type Query = string | string[] | undefined;
type Props = { searchParams: Promise<{ del?: Query; skapad?: Query; varning?: Query; kampanj?: Query }> };

const one = (value: Query) => (typeof value === "string" ? value : undefined);

/** ?kampanj=<id> visar en kampanj som är av, utan att välja den. */
export default async function SetupPage({ searchParams }: Props) {
  const { del, skapad, varning, kampanj } = await searchParams;
  const id = await getSelectedCampaign(one(kampanj));
  if (!id) return <main className="w-full max-w-[1180px] px-6 py-9 md:px-11"><NoCampaign /></main>;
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
