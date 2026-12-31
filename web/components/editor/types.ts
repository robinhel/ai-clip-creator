import { api } from "@/lib/api";
import type { BackgroundFile, Recipe } from "@/lib/recipe";

/** Det som är markerat: ord i undertexten (index i spårets ord), ett spår eller en skarv (index i recipe.cuts). */
export type Selection = { kind: "words"; indices: number[] } | { kind: "track"; id: string } | { kind: "cut"; index: number } | null;

/** Ett nytt recept i historiken. merge: samma nyckel i följd blir ett steg (en dragning). */
export type Apply = (recipe: Recipe, merge?: string) => void;

export type Tab = "transcript" | "captions" | "text" | "templates" | "layout" | "music" | "effects" | "media";

/** Biblioteket med bakgrundsvideor. files null: inte hämtat än. add: en ny uppladdad fil. */
export interface Backgrounds {
  files: BackgroundFile[] | null;
  error: string | null;
  add: (file: BackgroundFile) => void;
}

/** Props till panelerna Music och Media. time: spelhuvudet i receptets tid (från source.in). */
export interface PanelProps {
  recipe: Recipe;
  apply: Apply;
  clipId: number;
  time: number;
}

export type Zone = "tiktok" | "reels" | "shorts" | "off";

/** Overlayens src i receptet (overlays/x.png) som en adress via proxyn. */
export const overlayUrl = (src: string) => api.campaign.proxied(`/campaign/${src.replace(/^\/+/, "")}`);
