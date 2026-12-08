import type { Metadata } from "next";
import { RecipeBook } from "@/components/receptbok/RecipeBook";
import { NO_CAMPAIGN } from "@/lib/campaignName";
import { getSelectedCampaign } from "@/lib/selectedCampaign.server";

export const metadata: Metadata = { title: "Recipe book · Clips" };

/** Receptboken. Den valda kampanjen är förvalet; i General ingen kampanj. */
export default async function RecipeBookPage() {
  const id = await getSelectedCampaign();
  return <RecipeBook initialProfile={id === NO_CAMPAIGN ? "" : id} />;
}
