import { generalFetch } from "./generalApi";

// Förslag i Learning: ändringar av inställningar som du har satt själv. Appen ändrar dem aldrig utan ditt klick.

export interface Suggestion {
  field: "length" | "cold_open" | "hook_style";
  /** Bara nycklarna vars värde skiljer sig, i den ordning servern sparar dem. */
  changes: { key: string; old_value: unknown; new_value: unknown }[];
  why: string;
  /** Antal klipp förslaget bygger på. */
  clips: number;
}

export const suggestionsApi = {
  /** Servern räknar om förslaget och sparar det. 409 när det inte finns längre eller har andra värden än de som visades. */
  use: (id: string, { field, changes }: Pick<Suggestion, "field" | "changes">) =>
    generalFetch<{ changed: number; message: string }>(`/campaign/profiles/${encodeURIComponent(id)}/learning/suggestions`, {
      method: "POST",
      body: JSON.stringify({ field, changes }),
    }),
};
