import type { ClipSubscores } from "./types";

export interface ShownSubscore {
  label: string;
  points: number;
  /** Bågens namn under Arc. */
  hint?: string;
  title?: string;
}

const ARCS: Record<string, string> = {
  underdog_comeback: "Underdog to comeback",
  cocky_fail: "Cocky to fail",
  calm_chaos: "Calm to chaos",
  frustration_breakthrough: "Frustration to breakthrough",
  expectation_shock: "Expectation to shock",
};

/** Bågens namn i klartext. null för none, saknad eller okänd båge. */
export const arcName = (type: string | undefined) => (type && ARCS[type]) || null;

/** Delbetygen i den ordning de visas: Hook först, sedan de nya delarna när de finns (gamla klipp har dem inte). */
export function shownSubscores(s: ClipSubscores): ShownSubscore[] {
  const out: ShownSubscore[] = [{ label: "Hook", points: s.hook }];
  if (s.narrative != null) {
    out.push({ label: "Story", points: s.narrative, title: `The lowest of hook (${s.hook}), story (${s.story ?? 0}) and payoff (${s.payoff ?? 0}).` });
  }
  if (s.arc != null) out.push({ label: "Arc", points: s.arc, hint: arcName(s.arc_type) ?? undefined });
  if (s.opening != null) out.push({ label: "Opening", points: s.opening });
  out.push({ label: "Engagement", points: s.engagement }, { label: "Value", points: s.value }, { label: "Shareability", points: s.shareability });
  return out;
}

/** Hur poängen räknas. Formeln från berättelsebetyget gäller bara klipp med de nya delarna. */
export const scoreTitle = (s: ClipSubscores) =>
  s.narrative != null
    ? "The score is (2 × story + engagement + value + shareability + arc) × 100 / 150, adjusted against the other clips in the same video."
    : "The score is the sum of the subscores, adjusted against the other clips in the same video.";
