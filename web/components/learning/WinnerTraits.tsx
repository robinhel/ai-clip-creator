import type { WinnerTraits as Traits } from "@/lib/types";
import { collectingText, FEATURE_LABEL, sortTraits, traitValue } from "@/lib/winners";
import { CARD, Empty, Section } from "./shared";

/** "What makes winners": andel vinnare per egenskap, högst andel först. Under needed: hur många som är mätta. */
export function WinnerTraits({ traits }: { traits: Traits }) {
  const collecting = collectingText(traits);
  return (
    <Section id="winner-traits" title="What makes winners" hint="The share of your measured posts that became fast winners, per trait.">
      {collecting ? (
        <Empty>{collecting}</Empty>
      ) : (
        <ol className={`${CARD} divide-y divide-line py-1`}>
          {sortTraits(traits.traits).map((t) => (
            <li key={`${t.feature}-${t.value}`} data-trait={`${t.feature}:${t.value}`} className="flex items-baseline justify-between gap-4 py-2 text-sm">
              <span className="min-w-0 truncate">
                <span className="text-muted-foreground">{FEATURE_LABEL[t.feature] ?? t.feature}:</span> {traitValue(t.feature, t.value)}
              </span>
              <span className="shrink-0 tabular-nums">
                <span className="text-xs text-muted-foreground">
                  {t.winners}/{t.total}
                </span>{" "}
                <span className="font-semibold">{Math.round(t.share * 100)}%</span>
              </span>
            </li>
          ))}
        </ol>
      )}
    </Section>
  );
}
