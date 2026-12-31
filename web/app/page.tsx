import { redirect } from "next/navigation";
import { NO_CAMPAIGN } from "@/lib/campaignName";
import { CampaignOverview } from "@/components/CampaignOverview";
import { CostFrameCard } from "@/components/CostFrameCard";
import { TodayPanel } from "@/components/TodayPanel";
import { getSelectedCampaign } from "@/lib/selectedCampaign.server";

export const dynamic = "force-dynamic";

export default async function Page() {
  if (process.env.MAINTENANCE_MODE === "true") {
    return (
      <main className="flex min-h-screen items-center justify-center">
        <div className="text-center space-y-2">
          <p className="text-lg font-semibold">The service is paused</p>
          <p className="text-sm text-muted-foreground">The clip tool is turned off right now. Try again later.</p>
        </div>
      </main>
    );
  }

  const id = await getSelectedCampaign();
  // General har ingen Overview, Material eller Campaign setup (beslut 24).
  if (id === NO_CAMPAIGN) redirect("/create");
  // key: ny kampanj ger nytt tillstånd, inte förra kampanjens siffror. "Idag" överst, översikten kvar under.
  return (
    <div>
      <CostFrameCard />
      <section className="w-full max-w-[1180px] px-4 pt-6 sm:px-6 md:px-11 md:pt-9">
        <TodayPanel key={id} profile={id} />
      </section>
      <CampaignOverview key={id} profile={id} />
    </div>
  );
}
