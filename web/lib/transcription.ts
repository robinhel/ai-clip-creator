// Settings > Transcription: Opper i molnet eller en lokal Whisper-modell. Rena funktioner, testas i transcription.test.ts.
import { usd } from "./utils";
import type { CampaignRunCost, CostParts, TranscribeEngine, TranscriptionSetting } from "./types";

export const ENGINES: { id: TranscribeEngine; label: string; hint: string }[] = [
  { id: "opper", label: "Opper", hint: "cloud, fast, needs a key" },
  { id: "local", label: "Local", hint: "free, on this computer, slower" },
];

/** The chosen local model from the server's list: its size and whether it is downloaded. */
export function chosenModel(t: TranscriptionSetting): TranscriptionSetting["models"][number] | undefined {
  return t.models.find((m) => m.id === t.model);
}

/** Is the chosen local model already in the Hugging Face cache? */
export function modelDownloaded(t: TranscriptionSetting): boolean {
  return chosenModel(t)?.downloaded ?? false;
}

/** The line under the switch: what happens with the current choice. */
export function transcriptionNote(t: TranscriptionSetting): string {
  if (t.engine === "opper") {
    return t.opper_key
      ? "Opper transcribes in the cloud for about US$0.0021 per minute of audio. A 4 h VOD takes about 8 minutes and costs about US$0.50."
      : "Opper is chosen, but the Opper key is missing. Paste it in the Opper box, or choose Local.";
  }
  const size = `${chosenModel(t)?.size_gb ?? "?"} GB`;
  return modelDownloaded(t)
    ? `Whisper ${t.model} is downloaded (about ${size}). Transcription is free and runs on this computer.`
    : `Whisper ${t.model} is not downloaded yet. The first run downloads about ${size}, then it is reused.`;
}

/** Local transcription costs nothing; the cost texts say this instead of "Opper $0.00". */
export const FREE_TRANSCRIPTION = "Free transcription on this computer.";

/** "Opper $0.14, Claude $0.48", or only Claude when the transcription is local (Opper costs 0). */
export function costParts(cost: CostParts): string {
  const claude = `Claude ${usd.format(cost.claude_usd)}`;
  return cost.transcription_usd === 0 ? claude : `Opper ${usd.format(cost.transcription_usd)}, ${claude}`;
}

/** The start page's text after "About N min", up to the full stop: what finishing the VOD costs. In the fast mode only
 * the transcription costs, and nothing when it is local. */
export function finishCost(costUsd: number | null, cost: CostParts | null | undefined, fast: boolean): string {
  if (fast && cost) {
    return cost.transcription_usd === 0
      ? ` to finish. ${FREE_TRANSCRIPTION} The signals choose, without Claude`
      : ` and ${usd.format(cost.transcription_usd)} to finish (Opper only: the signals choose, without Claude)`;
  }
  const total = costUsd != null ? ` and ${usd.format(costUsd)}` : ", unknown cost,";
  return `${total} to finish${cost ? ` (${costParts(cost)})` : ""}`;
}

/** The run page's measured cost: "Cost: $0.14, 4 calls via the subscription, 2 via the API." Calls are Claude
 * calls only; the dollars also count transcription and Apify. Null when the run has used nothing yet. */
export function measuredCost(cost: CampaignRunCost): string | null {
  const { api, abonnemang } = cost.calls;
  if (cost.usd === 0 && api + abonnemang === 0) return null;
  return `Cost: ${usd.format(cost.usd)}, ${abonnemang} ${abonnemang === 1 ? "call" : "calls"} via the subscription, ${api} via the API.`;
}
