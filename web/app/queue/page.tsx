import type { Metadata } from "next";
import { QueueClient } from "@/components/QueueClient";
import { getSelectedCampaign } from "@/lib/selectedCampaign.server";

export const metadata: Metadata = { title: "Clips · Clips" };

type Query = string | string[] | undefined;

// ?tab=granska, ?tab=posta, ?tab=skicka-in eller ?tab=postade. Utan tab väljer sidan själv.
export default async function QueuePage({ searchParams }: { searchParams: Promise<{ tab?: Query }> }) {
  const [{ tab }, profile] = await Promise.all([searchParams, getSelectedCampaign()]);
  // key: ny kampanj ger nytt tillstånd, inte förra kampanjens klipp.
  return <QueueClient key={profile ?? ""} tab={typeof tab === "string" ? tab : undefined} profile={profile} />;
}
