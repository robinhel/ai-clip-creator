import type { CampaignLearning, CampaignTaste as TasteData, ProfileChanges } from "@/lib/types";
import { cn } from "@/lib/utils";
import { goingNumbers } from "./numbers";
import { num } from "./shared";

interface Step {
  value: string;
  label: string;
  /** Delen rutan hoppar till. Saknas när delen inte visas, då är rutan vanlig text. */
  href?: string;
  /** Något har hänt i steget som är värt att se. */
  hot?: boolean;
}

/** Hela lärandet i en rad: virala klipp, regler, dina svar, ja-andelen, visningar och appens ändringar. Varje ruta
 * hoppar ner till sin del. Ett tal som inte har laddats än visas som ett streck. */
export function LearningLoop({ data, learning, changes }: {
  data: TasteData;
  learning: CampaignLearning | null;
  changes: ProfileChanges | null;
}) {
  const going = learning ? goingNumbers(learning) : null;
  const answered = learning?.yes_rate_weeks.reduce((sum, w) => sum + w.yes + w.no, 0);
  const active = changes?.changes.filter((c) => c.status === "active").length;
  const dash = (n: number | null | undefined, text = (v: number) => num.format(v)) => (n == null ? "–" : text(n));
  const steps: Step[] = [
    { value: num.format(data.clips.length), label: "Viral clips found", href: "#viral" },
    { value: num.format(data.taste?.rules.length ?? 0), label: "Taste rules", href: "#learned" },
    { value: dash(answered), label: "Clips you judged, 8 weeks", href: learning ? "#going" : undefined },
    { value: dash(going?.yesPct, (v) => `${Math.round(v)}%`), label: "Your yes this week", href: learning ? "#going" : undefined, hot: going?.yesPct != null },
    { value: dash(going?.views), label: "Views on posted clips", href: learning ? "#top" : undefined },
    { value: dash(active), label: "Settings the app changed", href: "#changed", hot: Boolean(active) },
  ];
  return (
    <nav aria-label="How the app learns" className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
      {steps.map((s, i) => {
        const Box = s.href ? "a" : "div";
        return (
          <Box
            key={s.label}
            href={s.href}
            data-loop={s.label}
            className={cn(
              "relative rounded-xl border border-line bg-panel px-4 py-3",
              s.href && "transition-colors hover:bg-muted",
              s.hot && "shadow-[inset_0_-3px_0_var(--color-brand)]"
            )}
          >
            <span className="block text-2xl font-semibold tabular-nums">{s.value}</span>
            <span className="block text-xs text-muted-foreground">{s.label}</span>
            {i < steps.length - 1 && (
              <span aria-hidden className="absolute top-1/2 -right-2 z-10 hidden -translate-y-1/2 text-muted-foreground lg:block">
                &rsaquo;
              </span>
            )}
          </Box>
        );
      })}
    </nav>
  );
}
