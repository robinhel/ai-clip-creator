import { NoCampaign } from "@/components/CampaignSwitcher";
import { CampaignOverview } from "@/components/CampaignOverview";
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
  if (!id) return <main className="w-full max-w-[1180px] px-6 py-9 md:px-11"><NoCampaign /></main>;
  // key: ny kampanj ger nytt tillstånd, inte förra kampanjens siffror.
  return <CampaignOverview key={id} profile={id} />;
}
