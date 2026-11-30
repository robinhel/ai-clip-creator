import { describe, expect, it } from "vitest";
import { newlyPosted } from "./posted";
import type { CampaignClip, CampaignStatus } from "./types";

const clip = (id: number, status: CampaignStatus): CampaignClip => ({ id, status, title: `Clip ${id}` }) as CampaignClip;
const ids = (prev: CampaignClip[] | null, next: CampaignClip[] | null) => newlyPosted(prev, next).map((change) => change.next.id);

describe("newlyPosted", () => {
  it("hittar klippet som servern har gjort postat sedan förra läsningen", () => {
    const prev = [clip(1, "godkand"), clip(2, "godkand"), clip(3, "renderad")];
    const next = [clip(1, "postad"), clip(2, "godkand"), clip(3, "renderad")];
    const [change] = newlyPosted(prev, next);
    expect(change.prev.status).toBe("godkand");
    expect(change.next).toEqual(clip(1, "postad"));
    expect(newlyPosted(prev, next)).toHaveLength(1);
  });

  it("ger inget vid första läsningen, när det inte finns någon förra lista", () => {
    expect(ids(null, [clip(1, "postad")])).toEqual([]);
    expect(ids([clip(1, "godkand")], null)).toEqual([]);
  });

  it("ger inget en gång till när nästa läsning är likadan", () => {
    const posted = [clip(1, "postad")];
    expect(ids([clip(1, "godkand")], posted)).toEqual([1]);
    expect(ids(posted, posted)).toEqual([]);
    expect(ids(posted, [clip(1, "postad")])).toEqual([]);
  });

  it("räknar bara steget från Godkänd till Postad", () => {
    expect(ids([clip(1, "renderad")], [clip(1, "godkand")])).toEqual([]); // Ja i Att granska
    expect(ids([clip(1, "godkand")], [clip(1, "nekad")])).toEqual([]); // Ta bort
    expect(ids([clip(1, "godkand")], [clip(1, "postad_utan_lank")])).toEqual([]); // Postad utan länk
    expect(ids([clip(1, "postad")], [clip(1, "inskickad")])).toEqual([]);
    expect(ids([clip(1, "renderad")], [clip(1, "postad")])).toEqual([]);
  });

  it("struntar i klipp som är nya i listan eller har försvunnit", () => {
    expect(ids([clip(1, "godkand")], [clip(2, "postad")])).toEqual([]);
    expect(ids([clip(1, "godkand")], [])).toEqual([]);
  });

  it("tar med alla klipp som blev postade samtidigt, i listans ordning", () => {
    const prev = [clip(1, "godkand"), clip(2, "godkand")];
    expect(ids(prev, [clip(2, "postad"), clip(1, "postad")])).toEqual([2, 1]);
  });
});
