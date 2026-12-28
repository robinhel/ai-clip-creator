import type { Metadata } from "next";
import { Geist, Geist_Mono } from "next/font/google";
import { DemoBanner } from "@/components/DemoBanner";
import { SiteNav } from "@/components/SiteNav";
import { DEMO } from "@/lib/demo";
import { getProfiles, getSelectedCampaign } from "@/lib/selectedCampaign.server";
import "./globals.css";

const geistSans = Geist({
  variable: "--font-geist-sans",
  subsets: ["latin"],
});

const geistMono = Geist_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  title: { default: "robin-klipp-verktyg", template: "%s · robin-klipp-verktyg" },
  description: "Campaign clips from Twitch streams",
};

export default async function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  // Växlaren och sidan läser samma val. getProfiles hämtas en gång per sidvisning.
  const [profiles, selected] = await Promise.all([getProfiles(), getSelectedCampaign()]);
  return (
    <html
      lang="en"
      // Appen är alltid mörk; klassen slår på shadcn:s dark:-varianter.
      className={`dark ${geistSans.variable} ${geistMono.variable} h-full antialiased`}
    >
      <body className="min-h-full md:grid md:grid-cols-[220px_minmax(0,1fr)]">
        <SiteNav profiles={profiles} selected={selected} />
        <div className="flex min-w-0 flex-col">
          {DEMO && <DemoBanner />}
          {children}
        </div>
      </body>
    </html>
  );
}
