import { NextResponse, type NextRequest } from "next/server";
import { CAMPAIGN_COOKIE, oldCampaignLink } from "@/lib/selectedCampaign";

// En sida kan inte sätta en cookie i Next 16, därför en route handler.
// /campaigns/<id>?tab=... väljer kampanjen och leder till den nya sidan, så att gamla länkar fungerar.
export async function GET(request: NextRequest, { params }: { params: Promise<{ id: string }> }) {
  // En förhämtning av länken ska inte byta kampanj. Klicket hämtar sidan igen.
  if (request.headers.get("next-router-prefetch")) return new NextResponse(null, { status: 204 });
  const { id } = await params;
  const response = NextResponse.redirect(new URL(oldCampaignLink(request.nextUrl.searchParams), request.url));
  response.cookies.set(CAMPAIGN_COOKIE, id, { path: "/", maxAge: 60 * 60 * 24 * 365, sameSite: "lax" });
  return response;
}
