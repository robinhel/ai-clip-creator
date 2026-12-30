import { DEMO, demoFetch } from "./demo";
import type { OtherWinner } from "./types";

// General, läget utan kampanj (etapp C). Egen liten fetch mot proxyn, som overviewApi.ts och cleanupApi.ts.

/** Standardprofilen för General, under Settings (beslut 33). */
export interface GeneralSettings {
  /** false: General döljs under "Working in" när någon kampanj är igång. Saknas (demoläget): på. */
  active?: boolean;
  forbidden_words: string[];
  /** has_image: overlays/_ingen.png finns, också när overlay är av och file är null. */
  overlay: { required: boolean; file: string | null; has_image: boolean };
  caption: { template: string; hashtags: string[] };
}

/** Det som sparas med PUT. has_image räknar servern ut själv. */
export type GeneralSettingsBody = Omit<GeneralSettings, "overlay" | "active"> & {
  overlay: Omit<GeneralSettings["overlay"], "has_image">;
};

/** Texten för ett fel från servern: detail som text, eller det första felet i listan vid 422 från FastAPI. */
function errorMessage(status: number, detail: unknown): string {
  if (status === 503 && detail === "Backend unavailable") return "The app server is not running. Start it and press Try again.";
  if (typeof detail === "string") return detail;
  const first = Array.isArray(detail) ? (detail[0] as { msg?: unknown } | undefined)?.msg : undefined;
  return typeof first === "string" ? first : `The server answered with error ${status}. Try again.`;
}

export async function generalFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  if (DEMO) return demoFetch<T>(path, init);
  const res = await fetch(`/api${path}`, {
    ...init,
    // FormData: webbläsaren sätter typen med gränsen mellan delarna själv.
    headers: init.body instanceof FormData ? undefined : { "Content-Type": "application/json" },
  });
  if (res.ok) return res.json() as Promise<T>;
  let detail: unknown;
  try {
    detail = JSON.parse(await res.text()).detail;
  } catch {
    detail = undefined;
  }
  throw new Error(errorMessage(res.status, detail));
}

export const generalApi = {
  settings: () => generalFetch<GeneralSettings>("/campaign/general/settings"),
  save: (settings: GeneralSettingsBody) =>
    generalFetch<GeneralSettings>("/campaign/general/settings", { method: "PUT", body: JSON.stringify(settings) }),
  setActive: (active: boolean) =>
    generalFetch<GeneralSettings>("/campaign/general/active", { method: "PUT", body: JSON.stringify({ active }) }),
  overlay: (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return generalFetch<GeneralSettings>("/campaign/general/overlay", { method: "POST", body: form });
  },
  /** De allmänna toppklippen, samma form som en kampanjs winners. */
  winners: () => generalFetch<OtherWinner[]>("/campaign/general/winners"),
};

/** Ord eller hashtags från ett textfält: komma eller ny rad skiljer, tomma tas bort. Hashtags får också mellanslag. */
export const splitList = (text: string, spaces = false): string[] =>
  text
    .split(spaces ? /[\s,]+/ : /[,\n]+/)
    .map((w) => w.trim())
    .filter(Boolean);
