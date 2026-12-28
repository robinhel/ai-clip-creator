import type { Metadata } from "next";
import { HowItWorksClient } from "@/components/HowItWorksClient";

export const metadata: Metadata = { title: "How it works" };

export default function HowItWorksPage() {
  return <HowItWorksClient />;
}
