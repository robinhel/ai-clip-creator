import { generalFetch } from "./generalApi";

// Kontokollen i Learning: andras TikTok-konton och klippen som stack ut där.

/** Ett inlägg som fick många gånger fler visningar än kontots normala. */
export interface Outlier {
  url: string;
  title: string;
  views: number;
  /** Gånger kontots median. */
  times: number;
  length_s: number | null;
  posted_at: string;
}

/** Ett format som får fler eller färre visningar än kontots normala. */
export interface AccountFormat {
  feature: "length" | "title";
  /** Längden som "<20", "20-34" eller "50+", eller titelns typ: question, number, statement. */
  value: string;
  n: number;
  times: number;
  p: number;
}

export interface Account {
  handle: string;
  url: string;
  checked_at: string;
  /** Varför senaste kontrollen inte gick. Det som var sparat finns kvar i de andra fälten. */
  error: string | null;
  posts: number;
  /** Inlägg som är minst 7 dagar gamla. */
  mature: number;
  median: number | null;
  /** false: för få mogna inlägg att jämföra. */
  enough: boolean;
  trend: { state: "tiring" | "steady" | "growing"; ratio: number } | null;
  outliers: Outlier[];
  formats: AccountFormat[];
}

export interface AccountList {
  accounts: Account[];
  /** Namn på konton som appen redan har sett klipp från. */
  suggestions: string[];
}

const base = (id: string) => `/campaign/profiles/${encodeURIComponent(id)}/accounts`;

export const kontonApi = {
  list: (id: string) => generalFetch<AccountList>(base(id)),
  /** Lägger till ett konto, eller kontrollerar det igen. Tar 2 till 10 sekunder. */
  check: (id: string, account: string) => generalFetch<AccountList>(base(id), { method: "POST", body: JSON.stringify({ account }) }),
  remove: (id: string, handle: string) => generalFetch<AccountList>(`${base(id)}/${encodeURIComponent(handle)}`, { method: "DELETE" }),
};
