import { describe, expect, it } from "vitest";
import { menuFor, oldCampaignLink, pickCampaign, runningCampaigns, showGeneral } from "./selectedCampaign";

const profiles = [
  { name: "av", active: false },
  { name: "arkiv", active: true, archived: true },
  { name: "timmy", active: true },
  { name: "lacy", active: true, archived: false },
];

describe("pickCampaign", () => {
  it("keeps the cookie's campaign when it is running", () => {
    expect(pickCampaign(profiles, "lacy")).toBe("lacy");
  });
  it("picks the first running one when the cookie points at one that is off", () => {
    expect(pickCampaign(profiles, "av")).toBe("timmy");
  });
  it("skips an archived campaign", () => {
    expect(pickCampaign(profiles, "arkiv")).toBe("timmy");
  });
  it("picks the first running one without a cookie", () => {
    expect(pickCampaign(profiles, null)).toBe("timmy");
  });
  it("picks General when none is running", () => {
    expect(pickCampaign([{ name: "av", active: false }], "av")).toBe("_ingen");
    expect(pickCampaign([], null)).toBe("_ingen");
  });
  it("keeps General when the cookie says General", () => {
    expect(pickCampaign(profiles, "_ingen")).toBe("_ingen");
  });
  it("picks the first running one when the cookie points at a campaign that is gone", () => {
    expect(pickCampaign(profiles, "borta")).toBe("timmy");
  });
});

describe("General turned off", () => {
  it("picks the first running campaign when the cookie says General", () => {
    expect(pickCampaign(profiles, "_ingen", false)).toBe("timmy");
  });
  it("still picks General when no campaign is running", () => {
    expect(pickCampaign([{ name: "av", active: false }], "_ingen", false)).toBe("_ingen");
    expect(pickCampaign([], null, false)).toBe("_ingen");
  });
  it("picks the first running one when the selected campaign was deleted", () => {
    expect(pickCampaign(profiles, "raderad", false)).toBe("timmy");
    expect(pickCampaign(profiles, "raderad")).toBe("timmy");
  });
  it("hides General in the list only when a campaign is running", () => {
    expect(showGeneral(true, 2)).toBe(true);
    expect(showGeneral(false, 2)).toBe(false);
    expect(showGeneral(false, 0)).toBe(true);
  });
});

describe("runningCampaigns", () => {
  it("treats a missing archived as false", () => {
    expect(runningCampaigns(profiles).map((p) => p.name)).toEqual(["timmy", "lacy"]);
  });
});

describe("oldCampaignLink", () => {
  const link = (query: string) => oldCampaignLink(new URLSearchParams(query));
  it("sends each old tab to its new page", () => {
    expect(link("tab=skapa")).toBe("/create");
    expect(link("tab=klipp")).toBe("/queue");
    expect(link("tab=exempel")).toBe("/material");
    expect(link("tab=material")).toBe("/material");
    expect(link("tab=smak")).toBe("/learning");
    expect(link("tab=installningar&del=overlay")).toBe("/setup?del=overlay");
  });
  it("keeps the chat in old links", () => {
    expect(link("tab=skapa&chatt=12")).toBe("/create?chatt=12");
    expect(link("chatt=12")).toBe("/create?chatt=12");
  });
  it("handles the oldest links with the part as the tab", () => {
    expect(link("tab=facecam")).toBe("/setup?del=facecam");
    expect(link("del=exempel")).toBe("/material");
  });
  it("opens the setup for a new campaign, with the warning", () => {
    expect(link("skapad=1&varning=twitch")).toBe("/setup?skapad=1&varning=twitch");
  });
  it("goes to the overview without a tab", () => {
    expect(link("")).toBe("/");
    expect(link("tab=okand")).toBe("/");
  });
});

describe("menuFor", () => {
  const links = ["/", "/create", "/queue", "/learning", "/material", "/setup"].map((href) => ({ href }));
  it("shows only Create clips, Clips and Learning in General", () => {
    expect(menuFor(links, "_ingen").map((l) => l.href)).toEqual(["/create", "/queue", "/learning"]);
  });
  it("shows all links for a campaign", () => {
    expect(menuFor(links, "timmy")).toEqual(links);
  });
});
