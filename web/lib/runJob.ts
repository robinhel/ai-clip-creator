import type { CampaignRunDetail } from "./types";

type RunState = Pick<CampaignRunDetail, "status" | "job"> | null;

/** Körningen pågår, eller ett jobb som korta klipp går på en klar video (job satt, status kvar som done). */
export const runBusy = (run: RunState): boolean => run?.status === "pending" || run?.status === "running" || !!run?.job;

/** Sidan läser om medan körningen eller jobbet pågår, under Make clips campaign-ready again, och medan den väntar
 * på att ett nystartat jobb ska synas. Ingen tidsgräns: den slutar när job är null. */
export const shouldPoll = (run: RunState, { finishing, waiting }: { finishing: boolean; waiting: boolean }): boolean =>
  runBusy(run) || finishing || waiting;
