// Anropen för Receptboken. Allt går via proxyn /api, som lägger på API-nyckeln på servern.
import type { BookList, BookRecipe, Genre } from "./types";
import { DEMO, demoFetch } from "./demo";

const PROXY = "/api";
const BASE = "/campaign/receptbok";
const DOWN = "The app server is not responding. Start it and try again.";
export const BUSY = "An analysis is already running. Wait until it is done.";

class ApiError extends Error {
  constructor(message: string, public status: number) {
    super(message);
  }
}

async function send<T>(path: string, init: RequestInit = {}): Promise<T> {
  if (DEMO) return demoFetch<T>(path, init);
  let res: Response;
  try {
    res = await fetch(`${PROXY}${path}`, init);
  } catch {
    throw new Error(DOWN);
  }
  if (res.ok) return res.json() as Promise<T>;
  if (res.status === 409) throw new ApiError(BUSY, 409);
  const detail = await res.json().then((b) => b?.detail, () => undefined);
  if (res.status === 503 && detail === "Backend unavailable") throw new ApiError(DOWN, 503);
  throw new ApiError(typeof detail === "string" ? detail : `The server answered with error ${res.status}. Try again.`, res.status);
}

type Choice = { profile: string | null; genre: Genre | null };

export const receptbokApi = {
  /** Recepten, nyast först. 404 (demoläget eller en server utan Receptboken) ger en tom lista. */
  list: async ({ profile, genre }: Choice): Promise<BookList> => {
    const q = new URLSearchParams();
    if (profile) q.set("profile", profile);
    else if (genre) q.set("genre", genre);
    const query = q.toString();
    try {
      return await send<BookList>(`${BASE}${query ? `?${query}` : ""}`);
    } catch (err) {
      if ((err as { status?: number }).status === 404) return { running: false, recipes: [] };
      throw err;
    }
  },
  analyze: (body: Choice & { urls: string[] }) =>
    send<BookRecipe>(BASE, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  upload: (files: File[], profile: string | null, genre: Genre | null) => {
    const form = new FormData();
    for (const f of files) form.append("files", f);
    if (profile) form.append("profile", profile);
    if (genre) form.append("genre", genre);
    return send<BookRecipe>(`${BASE}/upload`, { method: "POST", body: form });
  },
  thumbUrl: (id: number, clip: number, n: number) => `${PROXY}${BASE}/${id}/thumbs/${clip}/${n}`,
};
