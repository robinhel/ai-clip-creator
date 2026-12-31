import type { CampaignLearning } from "@/lib/types";
import { bandText, luckText, scoreText } from "./checkText";
import { GOAL_VIEWS } from "./numbers";
import { CARD, num, ProgressBar, Section } from "./shared";

type Check = NonNullable<CampaignLearning["score_check"]>;

const clips = (n: number) => `${num.format(n)} ${n === 1 ? "clip" : "clips"}`;

/** Om viralpoängen stämmer med visningarna: svaret i en mening, risken för slump och tre grupper efter poäng.
 * Med för få klipp visas bara hur många som räknas, aldrig ett samband. */
export function ScoreCheck({ check }: { check: Check }) {
  const enough = check.state !== "too_few";
  return (
    <Section id="score" title="Does the viral score work?" hint="Compares each clip's score with the views it got. Counts all campaigns together.">
      <div className={`${CARD} space-y-3 text-sm`}>
        <div>
          <p data-score={check.state} className="text-lg font-semibold">
            {scoreText(check)}
          </p>
          {!enough && <ProgressBar value={check.n} needed={check.needed} />}
          {enough && check.state !== "no_link" && check.p != null && (
            <p>
              {luckText(check.p)} <span className="text-muted-foreground">· from {clips(check.n)}</span>
            </p>
          )}
        </div>
        {enough && check.bands.length > 0 && (
          <>
            <Bands bands={check.bands} />
            <p className="text-xs text-muted-foreground">
              The answer also looks at when each clip was posted. The groups do not, so they can look different.
            </p>
          </>
        )}
        <div className="space-y-1 text-xs text-muted-foreground">
          <p>A clip counts when it is posted, has a score, and the post is at least 7 days old.</p>
          {check.waiting > 0 && <p>Waiting: {clips(check.waiting)}. The post is too new, or has no views yet.</p>}
          {check.unscored > 0 && <p>Not counted: {clips(check.unscored)} without a score.</p>}
        </div>
      </div>
    </Section>
  );
}

/** Grupperna efter poäng, lägst först. */
function Bands({ bands }: { bands: Check["bands"] }) {
  return (
    <ol aria-label="Views by score, lowest score first" className="grid gap-2 sm:grid-cols-3">
      {bands.map((b, i) => (
        <li key={i} className="rounded-xl border border-line px-4 py-3">
          <p className="text-xs text-muted-foreground">
            {bandText(b)} · {clips(b.count)}
          </p>
          <p className="text-2xl font-bold tabular-nums">{num.format(b.median_views)}</p>
          <p className="text-xs text-muted-foreground">views for the middle clip</p>
          <p className="mt-1 text-xs">
            {b.reached} of {b.count} reached {num.format(GOAL_VIEWS)} views
          </p>
        </li>
      ))}
    </ol>
  );
}
