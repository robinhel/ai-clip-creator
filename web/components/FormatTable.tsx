"use client";

import { useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import type { CampaignClip, FormatStats } from "@/lib/types";

const count = new Intl.NumberFormat("en-US");
const percent = new Intl.NumberFormat("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const whole = (value: number | null) => (value == null ? "–" : count.format(Math.round(value)));

/**
 * Siffrorna per viralt format för vald kampanj, räknade på servern. Hämtas igen när kampanjen byts eller
 * klippen ändras, så att nya visningar syns. De är extra: null medan de hämtas eller om det inte gick.
 */
function useFormatStats(campaign: string, clips: CampaignClip[], initial: FormatStats[] | null) {
  const [stats, setStats] = useState(initial);
  // Servern har oftast redan hämtat siffrorna för sidans första kampanj och klipp.
  const fresh = useRef(initial !== null);
  useEffect(() => {
    if (fresh.current) {
      fresh.current = false;
      return;
    }
    let stale = false;
    api.campaign
      .viralFormats(campaign || undefined)
      .then((data) => {
        if (!stale) setStats(data);
      })
      .catch(() => {});
    return () => {
      stale = true;
    };
  }, [campaign, clips]);
  return stats;
}

/** Andelen klipp som når 2 000 visningar, som tal och som stapel. */
function Reached({ row }: { row: FormatStats }) {
  if (row.reached_pct == null) return <>–</>;
  return (
    <div className="ml-auto w-28">
      <span>
        {count.format(row.reached)} of {count.format(row.with_views)}
      </span>{" "}
      <span className="text-muted-foreground">({Math.round(row.reached_pct)} %)</span>
      <div aria-hidden className="mt-1 h-1.5 overflow-hidden rounded-full bg-line">
        <div className="h-full rounded-full bg-brand" style={{ width: `${row.reached_pct}%` }} />
      </div>
    </div>
  );
}

function FormatRow({ row }: { row: FormatStats }) {
  const cell = "py-2 pl-4 text-right align-top tabular-nums";
  const missing = row.posted - row.with_views;
  return (
    <tr data-viral-format={row.viral_format ?? ""}>
      <th scope="row" className={row.viral_format ? "py-2 text-left align-top font-medium" : "py-2 text-left align-top font-normal text-muted-foreground"}>
        {row.viral_format ?? "No format"}
      </th>
      <td className={cell}>
        {count.format(row.posted)}
        {missing > 0 && <span className="block text-xs text-muted-foreground">{count.format(missing)} without views</span>}
      </td>
      <td className={cell}>{whole(row.median_views)}</td>
      <td className={cell}>{whole(row.avg_views)}</td>
      <td className={cell}>
        <Reached row={row} />
      </td>
      <td className={cell}>{row.engagement == null ? "–" : `${percent.format(row.engagement)} %`}</td>
    </tr>
  );
}

interface Props {
  /** Vald kampanj i Statistik, "" för alla. */
  campaign: string;
  /** Klippen i Statistik. När de ändras hämtas siffrorna igen. */
  clips: CampaignClip[];
  /** Siffrorna från servern för sidans första kampanj. null: hämtas i webbläsaren. */
  initial?: FormatStats[] | null;
}

/** Postade klipp per viralt format: hur många, visningarna, andelen som når 2 000 och engagemanget. */
export function FormatTable({ campaign, clips, initial = null }: Props) {
  const stats = useFormatStats(campaign, clips, initial);
  if (!stats) return null;
  const head = "py-1.5 pl-4 text-right font-normal";
  return (
    <section aria-labelledby="format-rubrik" className="rounded-2xl border border-line bg-panel p-4">
      <h2 id="format-rubrik" className="text-lg font-semibold">
        Viral formats
      </h2>
      <p className="text-xs text-muted-foreground">
        Posted clips by the format they were made in, best median first. A clip&apos;s views are the sum of its posts.
      </p>
      {stats.length === 0 ? (
        <p className="mt-3 text-sm text-muted-foreground">No posted clips yet.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="mt-2 w-full min-w-[640px] text-sm">
            <thead>
              <tr className="text-xs text-muted-foreground">
                <th scope="col" className="py-1.5 text-left font-normal">
                  Format
                </th>
                <th scope="col" className={head}>
                  Posted clips
                </th>
                <th scope="col" className={head}>
                  Median views
                </th>
                <th scope="col" className={head}>
                  Average views
                </th>
                <th scope="col" className={head}>
                  Reached 2,000 views
                </th>
                <th scope="col" className={head}>
                  Engagement
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {stats.map((row) => (
                <FormatRow key={row.viral_format ?? ""} row={row} />
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
