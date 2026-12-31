import { afterEach, describe, expect, it, vi } from "vitest";
import { demoFetch } from "./demo";
import { kontonApi, type AccountList } from "./kontonApi";

const empty: AccountList = { accounts: [], suggestions: ["tjr.clips221"] };

describe("kontonApi", () => {
  afterEach(() => vi.unstubAllGlobals());

  function stubFetch(answer: unknown, status = 200) {
    const spy = vi.fn(async () => new Response(JSON.stringify(answer), { status }));
    vi.stubGlobal("fetch", spy);
    return () => spy.mock.calls[0] as unknown as [string, RequestInit | undefined];
  }

  it("läser kontona", async () => {
    const call = stubFetch(empty);
    expect(await kontonApi.list("tjr")).toEqual(empty);
    expect(call()[0]).toBe("/api/campaign/profiles/tjr/accounts");
  });

  it("skickar kontot som det skrevs", async () => {
    const call = stubFetch(empty);
    await kontonApi.check("tjr", "@tjr.clips221");
    const [url, init] = call();
    expect([url, init?.method, init?.body]).toEqual(["/api/campaign/profiles/tjr/accounts", "POST", '{"account":"@tjr.clips221"}']);
  });

  it("tar bort ett konto", async () => {
    const call = stubFetch(empty);
    await kontonApi.remove("tjr", "tjr.clips221");
    const [url, init] = call();
    expect([url, init?.method]).toEqual(["/api/campaign/profiles/tjr/accounts/tjr.clips221", "DELETE"]);
  });

  it("ger serverns text för ett ogiltigt namn", async () => {
    stubFetch({ detail: "This is not a TikTok account." }, 400);
    await expect(kontonApi.check("tjr", "??")).rejects.toThrow("This is not a TikTok account.");
  });
});

describe("demoläget", () => {
  it("har konton och kontrollen av poängen", async () => {
    const { accounts } = await demoFetch<AccountList>("/campaign/profiles/nova_plays/accounts");
    expect(accounts[0].outliers.length).toBeGreaterThan(0);
    expect(await demoFetch("/campaign/profiles/nova_plays/learning")).toMatchObject({ score_check: { state: "too_few", needed: 12 } });
  });
});
