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

/** Listan efter en rättelse: korten behåller sin gamla ordning, nya kort hamnar sist. Så hoppar inte sidan när betyget ändras. */
export function keepOrder<T extends { ref: string }>(previous: T[], next: T[]): T[] {
  const old = new Map(previous.map((c, i) => [c.ref, i]));
  const place = (c: T) => old.get(c.ref) ?? previous.length; // nya sist, i serverns ordning (sort är stabil)
  return [...next].sort((a, b) => place(a) - place(b));
}

/** Kreatörens namn att visa: nyckeln "cr-<brand>" betyder en kreatör från Content Rewards, och "cr-" ska inte synas. */
export const creatorName = (login: string): string => (login.startsWith("cr-") ? login.slice(3) : login);
