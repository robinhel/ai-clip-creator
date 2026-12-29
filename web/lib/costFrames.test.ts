import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "./api";
import type { CampaignSession } from "./types";
import { waitingFrames } from "./costFrames";

const session = (id: number, over: Partial<CampaignSession> = {}): CampaignSession => ({
  id,
  title: "Kazlic",
  name: "Kampanj Kazlic",
  budget_usd: 0,
  budget_wanted_usd: 5,
  closed_at: null,
  ...over,
});

describe("waitingFrames", () => {
  it("keeps only the open sessions with a proposed frame", () => {
    const list = [
      session(1),
      session(2, { budget_wanted_usd: null, budget_usd: 5 }),
      session(3, { closed_at: "2026-12-28T20:00:00+00:00" }),
      session(4, { budget_usd: 5, budget_wanted_usd: 8 }),
    ];
    expect(waitingFrames(list).map((s) => [s.id, s.wanted])).toEqual([[1, 5], [4, 8]]);
  });
});

describe("approveBudget", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("sends the shown sum and gives the server's text when the proposal has changed", async () => {
    const detail = "The proposed cost frame is now 10.00 dollars.";
    const spy = vi.fn(async (_url: string, _init?: RequestInit) => new Response(JSON.stringify({ detail }), { status: 409 }));
    vi.stubGlobal("fetch", spy);
    await expect(api.campaign.approveBudget(3, 5)).rejects.toThrow(detail);
    const [url, init] = spy.mock.calls[0];
    expect([url, init?.method, init?.body]).toEqual(["/api/campaign/sessions/3/budget", "POST", '{"usd":5}']);
  });
});
