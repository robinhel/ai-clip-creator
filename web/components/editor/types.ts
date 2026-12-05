import { api } from "@/lib/api";
import type { Recipe } from "@/lib/recipe";

/** Det som är markerat: ord i undertexten (index i spårets ord) eller ett spår. */
export type Selection = { kind: "words"; indices: number[] } | { kind: "track"; id: string } | null;

/** Ett nytt recept i historiken. merge: samma nyckel i följd blir ett steg (en dragning). */
export type Apply = (recipe: Recipe, merge?: string) => void;

export type Tab = "transcript" | "captions" | "text" | "templates" | "layout";

export type Zone = "tiktok" | "reels" | "shorts" | "off";

/** Overlayens src i receptet (overlays/x.png) som en adress via proxyn. */
export const overlayUrl = (src: string) => api.campaign.proxied(`/campaign/${src.replace(/^\/+/, "")}`);
