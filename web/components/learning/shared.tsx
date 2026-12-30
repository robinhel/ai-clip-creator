import type { ReactNode } from "react";
import { Loader2, RotateCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import type { ViralClip } from "@/lib/types";

export const num = new Intl.NumberFormat("en-US");
export const SOURCES: Record<ViralClip["source"], string> = {
  twitch: "Twitch",
  content_rewards: "Content Rewards",
  link: "Own link",
};
export const message = (err: unknown) => (err instanceof Error ? err.message : "Something went wrong. Try again.");
export const dateText = (iso: string) => new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short" });
export const whenText = (iso: string) =>
  new Date(iso).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

/** Knappen som arbetar just nu. Ett anrop i taget. */
export type Busy = "collect" | "link" | "analyse" | "efterlikna" | "recreate" | null;

/** Adressen till fliken Posted i Clips. Ersätter Stats. */
export const POSTED_HREF = "/queue?tab=postade";

export const CARD = "rounded-2xl border border-line bg-panel p-4";

/** En del av sidan: rubrik, kort förklaring, något till höger (en länk) och innehållet. id är ankaret loopen hoppar till. */
export function Section({
  id,
  title,
  hint,
  extra,
  children,
  className,
}: {
  id?: string;
  title: string;
  hint?: string;
  extra?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section id={id} className={cn("scroll-mt-6", className)}>
      <div className="mb-3 flex items-baseline justify-between gap-4">
        <div>
          <h2 className="text-lg font-semibold">{title}</h2>
          {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
        </div>
        {extra}
      </div>
      {children}
    </section>
  );
}

/** En kort text när det inte finns något att visa. */
export function Empty({ children }: { children: ReactNode }) {
  return <p className="text-sm text-muted-foreground">{children}</p>;
}

/** Hur långt det är kvar tills något räcker. Texten bredvid säger samma sak. */
export function ProgressBar({ value, needed }: { value: number; needed: number }) {
  const pct = needed > 0 ? Math.min(100, (value / needed) * 100) : 0;
  return (
    <div className="mt-2 h-2 overflow-hidden rounded-full bg-line" aria-hidden>
      <div className="h-full rounded-full bg-brand" style={{ width: `${pct}%` }} />
    </div>
  );
}

/** Medan Find like this startar sökningen. */
export function FindStatus() {
  return (
    <p role="status" className="mb-3 flex items-center gap-2 text-sm text-muted-foreground">
      <Loader2 className="size-4 animate-spin" aria-hidden /> Getting the model clip and searching… This can take a few
      minutes.
    </p>
  );
}

/** Ett fel från ett anrop. */
export function Alert({ children }: { children: ReactNode }) {
  return (
    <p role="alert" className="max-w-[640px] text-sm text-bad">
      {children}
    </p>
  );
}

/** Working… medan ett bakgrundsjobb körs, annars felet från anropet eller jobbet. */
export function JobStatus({ running, error }: { running: boolean; error: string | null }) {
  if (running) {
    return (
      <p role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
        <Loader2 className="size-4 animate-spin" aria-hidden /> Working… Downloading and measuring can take several
        minutes.
      </p>
    );
  }
  return error ? <Alert>{error}</Alert> : null;
}

/** Medan smaken laddas, eller felet med Try again. */
export function Loading({ error, onRetry }: { error: string | null; onRetry: () => void }) {
  if (error) {
    return (
      <div role="alert" className="max-w-[640px] space-y-3 text-sm">
        <p className="text-bad">{error}</p>
        <Button variant="outline" size="sm" onClick={onRetry}>
          <RotateCw aria-hidden />
          Try again
        </Button>
      </div>
    );
  }
  return (
    <p className="flex items-center gap-2 text-sm text-muted-foreground">
      <Loader2 className="size-4 animate-spin" aria-hidden /> Loading…
    </p>
  );
}
