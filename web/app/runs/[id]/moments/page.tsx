import type { Metadata } from "next";
import Link from "next/link";
import { MomentsList } from "@/components/MomentsList";

export const metadata: Metadata = { title: "Moments · Clips" };

export default async function MomentsPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return (
    <main className="w-full max-w-[1180px] px-6 py-9 md:px-11">
      <Link href={`/runs/${id}`} className="text-sm text-muted-foreground hover:text-foreground">
        ← Back to the project
      </Link>
      <h1 className="mt-2 mb-1 text-2xl font-semibold">Moments</h1>
      <p className="mb-5 text-sm text-muted-foreground">
        Claude picked these moments. Check the ones you want and press Clip these.
      </p>
      <MomentsList runId={Number(id)} />
    </main>
  );
}
