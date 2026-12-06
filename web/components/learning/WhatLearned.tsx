import { Check } from "lucide-react";
import type { GenreBase, Taste } from "@/lib/types";
import { CARD, Empty, whenText } from "./shared";

/** Smakreglerna med en bock var, och texten som Claude får hopfälld. base: genrens regler, när kampanjen har få egna
 * mätta klipp. */
export function WhatLearned({ taste, text, base }: { taste: Taste | null; text?: string; base?: GenreBase | null }) {
  return (
    <section id="learned" className={`${CARD} scroll-mt-6`}>
      <div className="mb-1 flex items-baseline justify-between gap-3">
        <h2 className="text-lg font-semibold">What the app learned</h2>
        {taste && (
          <span className="rounded-full border border-good/35 bg-good/10 px-2.5 py-0.5 text-xs text-good">
            {taste.rules.length} {taste.rules.length === 1 ? "rule" : "rules"}
          </span>
        )}
      </div>
      {!taste ? (
        <Empty>Not analysed yet. Press Analyse when the list has clips.</Empty>
      ) : (
        <>
          <p className="mb-2 text-xs text-muted-foreground">
            Taste rules from {taste.clip_ids.length} viral {taste.clip_ids.length === 1 ? "clip" : "clips"} in the niche.
            Updated {whenText(taste.updated)}.
          </p>
          <ul className="divide-y divide-line text-sm">
            {taste.rules.map((rule) => (
              <li key={rule} className="flex gap-2.5 py-2">
                <span className="mt-0.5 grid size-[18px] shrink-0 place-items-center rounded-full bg-good/15 text-good" aria-hidden>
                  <Check className="size-3" />
                </span>
                <span>{rule}</span>
              </li>
            ))}
          </ul>
          <details className="mt-3 rounded-[10px] border border-line bg-background px-3 py-2">
            <summary className="cursor-pointer text-[13px] text-muted-foreground">What Claude gets</summary>
            <p className="mt-2 whitespace-pre-line text-sm">{text || taste.summary_en}</p>
          </details>
        </>
      )}
      {base && base.rules.length > 0 && (
        <div className="mt-4 border-t border-line pt-3">
          <h3 className="text-[13px] font-medium">Base rules for {base.label}</h3>
          <p className="mb-1 text-xs text-muted-foreground">
            The campaign has few measured clips of its own, so Claude also gets the genre&apos;s rules. The campaign&apos;s
            taste wins when they disagree.
          </p>
          <ul className="list-disc space-y-0.5 pl-5 text-sm">
            {base.rules.map((r) => (
              <li key={r.text}>{r.text}</li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
