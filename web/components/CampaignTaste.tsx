"use client";

import { useState } from "react";
import { Loader2, Sparkles } from "lucide-react";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { FormatTable } from "@/components/FormatTable";
import { OtherWinners } from "@/components/OtherWinners";
import { Accounts } from "@/components/learning/Accounts";
import { Examples } from "@/components/learning/Examples";
import { HowItIsGoing } from "@/components/learning/HowItIsGoing";
import { useChanges, useLearning, useTaste } from "@/components/learning/hooks";
import { LearningLoop } from "@/components/learning/LearningLoop";
import { OwnWinners } from "@/components/learning/OwnWinners";
import { Recreate } from "@/components/learning/Recreate";
import { Alert, type Busy, JobStatus, Loading, message, whenText } from "@/components/learning/shared";
import { ScoreCheck } from "@/components/learning/ScoreCheck";
import { TopClips } from "@/components/learning/TopClips";
import { ViralClips } from "@/components/learning/ViralClips";
import { WhatChanged } from "@/components/learning/WhatChanged";
import { WhatLearned } from "@/components/learning/WhatLearned";
import { WinnerTraits } from "@/components/learning/WinnerTraits";
import type { Genre, CampaignTaste as TasteData } from "@/lib/types";

/** Felet från ett anrop, och knappen det hör till. */
type ActError = { kind: Busy; text: string };

/** Felet från starten av efterlikna, annars null. */
const efterliknaError = (error: ActError | null) => (error?.kind === "efterlikna" ? error.text : null);
/** Felet från smakens knappar, annars null. */
const tasteError = (error: ActError | null) => (error && error.kind !== "efterlikna" ? error.text : null);

/** Raden under smakens knappar. Efterlikna har sin egen rad under sin knapp, med sitt eget fel. */
function tasteStatus(data: TasteData, error: ActError | null) {
  const making = data.efterlikna?.state === "running";
  return { running: Boolean(data.running) && !making, error: tasteError(error) ?? data.error ?? null };
}

/** Learning: loopen överst, vad appen har lärt sig och ändrat, hur det går, toppklipp och format, exemplen, de
 * virala klippen, efterlikna och andras vinnare. Ordningen följer skissen "Skiss - Learning och General". */
export function CampaignTaste({ id, genre = null }: { id: string; genre?: Genre | null }) {
  const { data, setData, loadError, retry } = useTaste(id);
  const tasteUpdated = data ? (data.taste?.updated ?? "") : null;
  const { learning, error: learningError, reload: reloadLearning } = useLearning(id, tasteUpdated);
  const changes = useChanges(id, tasteUpdated);
  /** Ångra och ett använt förslag ändrar båda listorna. */
  const reloadChanges = () => {
    changes.reload();
    reloadLearning();
  };
  const [error, setError] = useState<ActError | null>(null);
  const [busy, setBusy] = useState<Busy>(null);
  const [recreating, setRecreating] = useState<string | null>(null);

  /** Ett anrop i taget. true när det gick. */
  async function act(kind: Exclude<Busy, null>, call: () => Promise<TasteData>) {
    setBusy(kind);
    setError(null);
    try {
      const next = await call();
      setData((prev) => ({ ...prev, ...next })); // 202-svaren saknar text och error
      return true;
    } catch (err) {
      setError({ kind, text: message(err) });
      return false;
    } finally {
      setBusy(null);
    }
  }

  if (!data) return <Loading error={loadError} onRetry={retry} />;

  const spin = (kind: Busy) => busy === kind && <Loader2 className="animate-spin" aria-hidden />;
  const { taste, clips, text, running = false } = data;
  const blocked = busy !== null || running;

  return (
    <div className="space-y-9">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <p className="max-w-[620px] text-sm text-muted-foreground">
          What the app has learned, what it changed, and how it is going. The app finds other people&apos;s viral clips in
          the niche and works out how they were made. Claude gets the rules and examples when it picks clips.
        </p>
        <div className="space-y-2">
          <div className="flex flex-wrap gap-2">
            <Button onClick={() => act("collect", () => api.campaign.profile.collectViral(id))} disabled={blocked}>
              {spin("collect")}
              Fetch viral clips
            </Button>
            <Button
              variant="outline"
              onClick={() => act("analyse", () => api.campaign.profile.analyseTaste(id))}
              disabled={blocked || clips.length === 0}
            >
              {busy === "analyse" ? spin("analyse") : <Sparkles aria-hidden />}
              Analyse
            </Button>
          </div>
          {taste && (
            <p className="text-xs text-muted-foreground">
              Last analysed {whenText(taste.updated)} · from {taste.clip_ids.length} {taste.clip_ids.length === 1 ? "clip" : "clips"}
            </p>
          )}
        </div>
      </div>
      <JobStatus {...tasteStatus(data, error)} />

      <LearningLoop data={data} learning={learning} changes={changes.changes} />

      <div className="grid gap-4 lg:grid-cols-2">
        <WhatLearned taste={taste} text={text} base={changes.changes?.base} />
        <WhatChanged key={id} id={id} {...changes} suggestions={learning?.suggestions} reload={reloadChanges} />
      </div>

      {learningError && <Alert>How it is going could not be loaded. {learningError}</Alert>}
      {learning && (
        <>
          <HowItIsGoing learning={learning} />
          {learning.score_check && <ScoreCheck check={learning.score_check} />}
          <TopClips views={learning.views} />
          {learning.own_winners && <OwnWinners winners={learning.own_winners} />}
          {learning.winner_traits && <WinnerTraits traits={learning.winner_traits} />}
        </>
      )}
      <FormatTable campaign={id} />
      {learning && <Examples examples={learning.examples} />}

      <ViralClips
        clips={clips}
        busy={busy}
        blocked={blocked}
        busyUrl={busy === "recreate" ? recreating : null}
        genre={genre}
        onAdd={(url, views, linkGenre) => act("link", () => api.campaign.profile.addViralLink(id, url, views, linkGenre))}
        onSuggest={(url) => api.campaign.profile.suggestGenre(id, url)}
        onRecreate={(url) => {
          setRecreating(url);
          // 202 utan smaken: running gör att sidan läser smaken tills jobbet är klart
          void act("recreate", () => api.campaign.profile.recreate(id, url).then(() => ({ ...data, running: true })));
        }}
      />
      <Recreate
        id={id}
        busy={busy}
        blocked={blocked}
        job={data.efterlikna}
        error={efterliknaError(error)}
        onStart={(body) => act("efterlikna", () => api.campaign.profile.efterlikna(id, body))}
      />
      <Accounts key={id} profileId={id} />
      <OtherWinners profileId={id} />
    </div>
  );
}
