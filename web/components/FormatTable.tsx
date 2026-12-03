"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import { message } from "@/components/learning/shared";
import type { FormatStats } from "@/lib/types";

const count = new Intl.NumberFormat("en-US");
const percent = new Intl.NumberFormat("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const whole = (value: number | null) => (value == null ? "–" : count.format(Math.round(value)));

/** Siffrorna per viralt format för kampanjen, räknade på servern. Hämtas igen när kampanjen byts. stats är null
 * medan de hämtas eller om det inte gick; error är felet. Utan kampanj: alla kampanjer (General). */
function useFormatStats(campaign?: string) {
  const [stats, setStats] = useState<FormatStats[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let stale = false;
    setStats(null);
    setError(null);
    api.campaign
      .viralFormats(campaign)
      .then((data) => {
        if (!stale) setStats(data);
      })
      .catch((err) => {
        if (!stale) setError(message(err));
      });
    return () => {
      stale = true;
    };
  }, [campaign]);
  return { stats, error };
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

/** Postade klipp per viralt format i Learning: hur många, visningarna, andelen som når 2 000 och engagemanget. */
export function FormatTable({ campaign }: { campaign?: string }) {
  const { stats, error } = useFormatStats(campaign);
  if (!stats && !error) return null;
  const head = "py-1.5 pl-4 text-right font-normal";
  return (
    <section id="formats" aria-labelledby="format-rubrik" className="scroll-mt-6 rounded-2xl border border-line bg-panel p-4">
      <h2 id="format-rubrik" className="text-lg font-semibold">
        Viral formats
      </h2>
      <p className="text-xs text-muted-foreground">
        Posted clips by the format they were made in, best median first. A clip&apos;s views are the sum of its posts.
      </p>
      {!stats ? (
        <p role="alert" className="mt-3 text-sm text-bad">
          Could not load the formats. {error}
        </p>
      ) : stats.length === 0 ? (
        <p className="mt-3 text-sm text-muted-foreground">No posted clips with a format yet.</p>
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
