import { FormatTable } from "@/components/FormatTable";
import { OtherWinners } from "@/components/OtherWinners";
import { NO_CAMPAIGN } from "@/lib/campaignName";

/** Learning i General (skissen 3b): de allmänna toppklippen och virala format för alla kampanjer. */
export function GeneralLearning() {
  return (
    <main className="w-full max-w-[1180px] space-y-8 px-6 py-9 md:px-11">
      <div>
        <h1 className="text-3xl font-bold tracking-tight">Learning</h1>
        <p className="mt-1.5 text-muted-foreground">
          General: what works across all campaigns the scout has read. No taste rules or app changes here, because
          General has no campaign.
        </p>
      </div>
      <OtherWinners profileId={NO_CAMPAIGN} />
      <FormatTable />
    </main>
  );
}
