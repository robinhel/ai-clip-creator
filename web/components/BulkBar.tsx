"use client";

import { Loader2, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import type { BulkResult } from "@/lib/bulk";

export interface BulkAction {
  label: string;
  run: () => void;
  variant?: "default" | "outline";
  disabled?: boolean;
}

/** Raden över listan i kön: markera alla, antalet valda, massåtgärderna och resultatet per klipp. */
export function BulkBar({
  selected,
  total,
  actions,
  busy,
  result,
  titleOf,
  onSelectAll,
  onClear,
  onCloseResult,
}: {
  selected: number;
  total: number;
  actions: BulkAction[];
  busy: boolean;
  result: { text: string; rows: BulkResult[] } | null;
  titleOf: (id: number) => string;
  onSelectAll: () => void;
  onClear: () => void;
  onCloseResult: () => void;
}) {
  const failed = result?.rows.some((r) => !r.ok);
  return (
    <div className="mt-4 rounded-xl border border-line bg-panel px-3 py-2 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <label className="flex cursor-pointer items-center gap-1.5">
          <input
            type="checkbox"
            checked={total > 0 && selected === total}
            ref={(el) => {
              if (el) el.indeterminate = selected > 0 && selected < total;
            }}
            onChange={() => (selected === total ? onClear() : onSelectAll())}
            className="size-4 accent-[var(--brand,#7c5cff)]"
            aria-label="Select all"
          />
          Select all
        </label>
        <span className="text-muted-foreground tabular-nums">{selected} selected</span>
        {selected > 0 && (
          <Button size="sm" variant="ghost" disabled={busy} onClick={onClear}>
            Clear
          </Button>
        )}
        <span className="ml-auto flex flex-wrap gap-2">
          {busy && <Loader2 className="size-4 animate-spin self-center" aria-hidden />}
          {actions.map((a) => (
            <Button key={a.label} size="sm" variant={a.variant ?? "outline"} disabled={busy || selected === 0 || a.disabled} onClick={a.run}>
              {a.label}
            </Button>
          ))}
        </span>
      </div>
      {result && (
        <div role="status" className="mt-2 border-t border-line pt-2">
          <div className="flex items-start gap-2">
            <p className={failed ? "text-warn" : "text-good"}>{result.text}</p>
            <Button size="icon-sm" variant="ghost" className="ml-auto" aria-label="Close" onClick={onCloseResult}>
              <X aria-hidden />
            </Button>
          </div>
          {(result.rows.length > 1 || result.rows.some((r) => r.note)) && (
            <ul className="mt-1 space-y-0.5 text-xs">
              {result.rows.map((r) => (
                <li key={r.id} className={r.ok ? "text-muted-foreground" : "text-bad"}>
                  {titleOf(r.id)}: {r.ok ? (r.note ?? "done") : r.error}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
