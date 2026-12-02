import type { TasteExample } from "@/lib/types";
import { CARD, Empty, num, Section, SOURCES } from "./shared";

const seconds = (s: number | null) => (s == null ? null : `${s.toFixed(1)} s`);

/** Mätta drag i ett exempel: längd, första klippet, payoff och text i början. */
function traits(e: TasteExample): string[] {
  const parts = [
    seconds(e.length_s) && `${seconds(e.length_s)} long`,
    seconds(e.first_cut_s) && `first cut at ${seconds(e.first_cut_s)}`,
    seconds(e.payoff_s) && `payoff at ${seconds(e.payoff_s)}`,
    e.hook_text && `text hook "${e.hook_text}"`,
  ];
  return parts.filter((p): p is string => Boolean(p));
}

/** Exemplen Claude får: orden i strömmen, dragen som etiketter och varför. Utan titel, som i smakfilen. */
export function Examples({ examples }: { examples: TasteExample[] }) {
  return (
    <Section id="examples" title="Examples Claude learns from" hint="The words in the stream, the measured traits and why it worked.">
      {examples.length === 0 ? (
        <Empty>No examples yet. Press Analyse to make them.</Empty>
      ) : (
        <ol className="grid gap-3 md:grid-cols-2">
          {examples.map((e) => (
            <li key={e.id} className={`${CARD} space-y-2 text-sm`}>
              <p className="text-xs text-muted-foreground">
                {[SOURCES[e.source] ?? e.source, e.views != null && `${num.format(e.views)} views`].filter(Boolean).join(" · ")}
              </p>
              {e.transcript && <p className="italic">&ldquo;{e.transcript}&rdquo;</p>}
              {traits(e).length > 0 && (
                <ul className="flex flex-wrap gap-1.5">
                  {traits(e).map((t) => (
                    <li key={t} className="rounded-full border border-line bg-background px-2.5 py-0.5 text-xs">
                      {t}
                    </li>
                  ))}
                </ul>
              )}
              {e.why && <p>Why: {e.why}</p>}
            </li>
          ))}
        </ol>
      )}
    </Section>
  );
}
