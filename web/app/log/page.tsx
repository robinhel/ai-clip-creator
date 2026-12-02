import { redirect } from "next/navigation";

// Stats är borttagen. Gamla länkar leder till Clips, fliken Posted, med samma statusfilter.
type Props = { searchParams: Promise<{ status?: string | string[] }> };

export default async function LogPage({ searchParams }: Props) {
  const { status } = await searchParams;
  redirect(`/queue?tab=postade${typeof status === "string" ? `&status=${encodeURIComponent(status)}` : ""}`);
}
