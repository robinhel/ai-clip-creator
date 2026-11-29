import type { Metadata } from "next";
import { ClipLogClient } from "@/components/ClipLogClient";
import { parseFilter } from "@/lib/statistik";
import { serverApi } from "@/lib/server-api";

export const metadata: Metadata = { title: "Statistik · Klipp" };

// Data hämtas vid varje besök, så att sidan syns med innehåll innan JavaScript har laddats.
export const dynamic = "force-dynamic";

type Query = string | string[] | undefined;
type Props = { searchParams: Promise<{ status?: Query; kampanj?: Query }> };

const one = (value: Query) => (typeof value === "string" ? value : undefined);

export default async function LogPage({ searchParams }: Props) {
  const { status, kampanj } = await searchParams;
  const [summary, clips, formats] = await Promise.all([
    serverApi.summary(),
    serverApi.clips(true),
    serverApi.viralFormats(one(kampanj)),
  ]);
  return (
    <ClipLogClient
      initialSummary={summary}
      initialClips={clips}
      initialFormats={formats}
      initialFilter={parseFilter(one(status))}
      initialCampaign={one(kampanj) ?? ""}
      now={Date.now()}
    />
  );
}
