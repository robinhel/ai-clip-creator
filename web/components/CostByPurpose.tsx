"use client";

import { useEffect, useState } from "react";
import { overviewApi } from "@/lib/overviewApi";
import { costRows } from "@/lib/overviewData";
import type { CampaignSummary } from "@/lib/types";

const usd = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
const count = new Intl.NumberFormat("en-US");
const monthName = new Intl.DateTimeFormat("en-US", { month: "long" });
// En färg per syfte, dyrast först. Fler syften än färger börjar om.
const COLORS = ["#7c5cff", "#38bdf8", "#22c55e", "#f5b83d", "#ec4899", "#a3a3ad", "#f97316", "#14b8a6"];

type Budget = CampaignSummary["budget"];

/** Månadens kostnad per syfte, för hela appen (inte en kampanj). Ur budget i GET /campaign/summary. */
export function CostByPurpose() {
  const [budget, setBudget] = useState<Budget | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    overviewApi
      .summary()
      .then((s) => setBudget(s.budget))
      .catch((err) => setError(err instanceof Error ? err.message : "Could not load the cost"));
  }, []);

  return (
    <section aria-label="Cost this month" className="mt-4 rounded-2xl border border-line bg-panel p-5">
      <div className="flex flex-wrap items-baseline justify-between gap-3">
        <h2 className="text-lg font-semibold">Cost this month</h2>
        {budget && (
          <p className="tabular-nums">
            <span className="font-bold">{usd.format(budget.month_usd)}</span>{" "}
            <span className="text-muted-foreground">of {usd.format(budget.month_cap_usd)}</span>
          </p>
        )}
      </div>
      {error && (
        <p role="alert" className="mt-3 rounded-lg border border-[#4d1d1d] bg-[#1c0f10] px-3 py-2 text-sm text-[#fca5a5]">
          {error}
        </p>
      )}
      {!budget && !error && <p className="mt-2 text-sm text-muted-foreground">Loading the cost…</p>}
      {budget && <CostDetails budget={budget} />}
    </section>
  );
}

function CostDetails({ budget }: { budget: Budget }) {
  const { rows, calls, usd: total } = costRows(budget.by_purpose);
  const cap = budget.month_cap_usd;
  const used = cap > 0 ? Math.round((budget.month_usd / cap) * 100) : 0;
  // Varje syfte är en bit av stapeln, i procent av månadens tak.
  const widths = rows.map((row) => (cap > 0 ? (row.usd / cap) * 100 : 0));
  const starts = widths.map((_, i) => widths.slice(0, i).reduce((s, w) => s + w, 0));
  return (
    <>
      <p className="mt-0.5 text-sm text-muted-foreground">
        What the app spent in {monthName.format(new Date())}, per purpose. Today: {usd.format(budget.today_usd)}.
      </p>
      <svg role="img" aria-label={`${used}% of the month's budget used`} viewBox="0 0 100 4" preserveAspectRatio="none" className="mt-4 h-3 w-full">
        <rect width={100} height={4} rx={1} className="fill-line" />
        {rows.map((row, i) =>
          starts[i] < 100 ? (
            <rect key={row.purpose} x={starts[i]} width={Math.min(widths[i], 100 - starts[i])} height={4} fill={COLORS[i % COLORS.length]} />
          ) : null
        )}
      </svg>
      <div className="mt-1.5 flex justify-between text-xs text-muted-foreground">
        <span>{used}% of the month&apos;s budget</span>
        <span>{usd.format(Math.max(cap - budget.month_usd, 0))} left</span>
      </div>
      {rows.length === 0 ? (
        <p className="mt-4 text-sm text-muted-foreground">Nothing has cost money this month.</p>
      ) : (
        <table className="mt-4 w-full text-sm">
          <thead>
            <tr className="border-b border-line text-left text-xs text-muted-foreground">
              <th className="py-2 font-normal">Purpose</th>
              <th className="py-2 text-right font-normal">Calls</th>
              <th className="py-2 text-right font-normal">Cost</th>
              <th className="py-2 text-right font-normal">Share</th>
            </tr>
          </thead>
          <tbody className="tabular-nums">
            {rows.map((row, i) => (
              <tr key={row.purpose} data-purpose={row.purpose} className="border-b border-line">
                <td className="py-2">
                  <span aria-hidden className="mr-2 inline-block size-2.5 rounded-sm" style={{ background: COLORS[i % COLORS.length] }} />
                  {row.label}
                  {row.label !== row.purpose && <span className="ml-1.5 text-xs text-muted-foreground">{row.purpose}</span>}
                </td>
                <td className="py-2 text-right">{count.format(row.calls)}</td>
                <td className="py-2 text-right">{usd.format(row.usd)}</td>
                <td className="py-2 text-right">{row.share}%</td>
              </tr>
            ))}
            <tr className="font-semibold">
              <td className="py-2">Total</td>
              <td className="py-2 text-right">{count.format(calls)}</td>
              <td className="py-2 text-right">{usd.format(total)}</td>
              <td className="py-2 text-right">{total > 0 ? "100%" : "0%"}</td>
            </tr>
          </tbody>
        </table>
      )}
    </>
  );
}
