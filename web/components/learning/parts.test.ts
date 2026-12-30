import { createElement as h, type FunctionComponent } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import type { Account } from "@/lib/kontonApi";
import type { Suggestion } from "@/lib/suggestionsApi";
import { AccountCards } from "./Accounts";
import { ScoreCheck } from "./ScoreCheck";
import { WhatChanged } from "./WhatChanged";

// Ritar delarna till HTML, utan webbläsare: texten, länkarna och knapparna, men inte klicken.
vi.mock("next/navigation", () => ({ useRouter: () => ({}) }));

/** HTML utan React-kommentarerna mellan textbitarna. */
const draw = <P extends object>(part: FunctionComponent<P>, props: P) => renderToStaticMarkup(h(part, props)).replaceAll("<!-- -->", "");

describe("ScoreCheck", () => {
  const band = { score_min: 40, score_max: 52, count: 4, median_views: 260, reached: 1 };
  const check = { n: 12, needed: 12, waiting: 1, unscored: 0, rho: 0.6, p: 0.03, bands: [band], clips: [] };

  it("visar svaret, risken för slump och grupperna", () => {
    const html = draw(ScoreCheck, { check: { ...check, state: "works" } });
    expect(html).toContain("Yes. Clips with a higher score got more views.");
    expect(html).toContain("Risk that this is luck: 3%");
    expect(html).toContain("1 of 4 reached 2,000 views");
    expect(html).toContain("Waiting: 1 clip.");
  });

  it("nämner inte slump när det inte finns något samband", () => {
    const html = draw(ScoreCheck, { check: { ...check, state: "no_link", p: 0.6 } });
    expect(html).toContain("Not so far.");
    expect(html).toContain("Score 40 to 52");
    expect(html).not.toContain("luck");
  });
});

describe("AccountCards", () => {
  const url = "https://www.tiktok.com/@nova";
  const outlier = (n: number) => ({ url: `${url}/video/${n}`, title: `Clip ${n}`, views: 9000, times: 10, length_s: 24, posted_at: "2026-12-01T00:00:00+00:00" });
  const account: Account = {
    handle: "nova", url, checked_at: "2026-12-28T00:00:00+00:00", error: null, posts: 60, mature: 52, median: 900, enough: true,
    trend: { state: "steady", ratio: 1 }, outliers: [outlier(1), outlier(2)], formats: [{ feature: "length", value: "20-34", n: 18, times: 2.1, p: 0.02 }],
  };
  const idle = { url: null, busy: false, error: null, start: () => undefined };
  const cards = (find: Partial<typeof idle> | { url: string; error: string }) =>
    draw(AccountCards, { accounts: [account], busy: null, blocked: false, onCheck: () => undefined, onRemove: () => undefined, find: { ...idle, ...find } });

  it("länkar till kontot och klippen, och har knapparna", () => {
    const html = cards({});
    expect(html).toContain(`href="${url}"`);
    expect(html).toContain(`href="${url}/video/1"`);
    for (const label of ["Check again: @nova", "Remove @nova", "Find like this: Clip 1"]) expect(html).toContain(`aria-label="${label}"`);
    expect(html).toContain("Clips of 20-34 s get 2.1x normal");
    expect(html).not.toContain('role="alert"');
  });

  it("visar felet från Find like this vid klippet man klickade på", () => {
    const [, first, second] = cards({ url: `${url}/video/2`, error: "The search could not start." }).split("Find like this: ");
    expect(first).not.toContain("The search could not start.");
    expect(second).toContain("The search could not start.");
  });
});

describe("WhatChanged", () => {
  const suggestion: Suggestion = {
    field: "length", why: "Top clips are 27 s long.", clips: 63,
    changes: [{ key: "clip.min_seconds", old_value: 8, new_value: 17 }, { key: "clip.max_seconds", old_value: 15, new_value: 37 }],
  };
  const row = { id: 1, key: "edit.cold_open", old_value: true, new_value: false, why: "Why not.", at: "2026-12-28T00:00:00+00:00", undone_at: null };
  const props = { id: "tjr", error: null, reload: () => undefined };

  it("visar förslaget med knappen, och Ångra bara för en ändring som gäller", () => {
    const changes = { progress: { measured: 30, needed: 30 }, changes: [{ ...row, status: "active" as const }, { ...row, id: 2, status: "undone" as const }] };
    const html = draw(WhatChanged, { ...props, suggestions: [suggestion], changes });
    expect(html).toContain('aria-label="Use this: Clip length 17-37 s"');
    expect(html).toContain("Based on 63 clips");
    expect(html.match(/Undo<\/button>/g)).toHaveLength(1);
  });

  it("visar hur många klipp som är mätta när inget är ändrat", () => {
    const html = draw(WhatChanged, { ...props, changes: { progress: { measured: 12, needed: 30 }, changes: [] } });
    expect(html).toContain("12 of 30 clips measured");
    expect(html).not.toContain("Suggestions");
  });
});
