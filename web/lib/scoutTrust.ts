import type { OrganizerExperience } from "./types";

/** Robins rättelse av kreatören: ett heltal 0–20, annars undefined. */
export function parseCreatorPoints(text: string): number | undefined {
  const value = Number(text.trim());
  return text.trim() !== "" && Number.isInteger(value) && value >= 0 && value <= 20 ? value : undefined;
}

/** Till exempel "3 paid, 1 rejected, 0 unpaid". */
export function experienceText(e: OrganizerExperience): string {
  return `${e.paid} paid, ${e.rejected} rejected, ${e.unpaid} unpaid`;
}
