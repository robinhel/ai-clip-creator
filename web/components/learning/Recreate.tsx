"use client";

import { useState } from "react";
import Link from "next/link";
import { Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import type { EfterliknaJob, FormatChoice } from "@/lib/types";
import { useFormats } from "./hooks";
import { Alert, type Busy, CARD, Section } from "./shared";

const VOD_ID = /^[A-Za-z0-9_-]{1,80}$/; // mappens namn i work/, som servern kräver
const MOST_CLIPS = 20;

export type EfterliknaBody = { vod_id: string; format: string; max: number; game: string | null };
/** Fälten som de står i formuläret. */
type EfterliknaFields = { vod: string; format: string; max: string; game: string };

/** Antalet klipp i fältet: ett heltal från 1 till 20, annars null. */
function parseMax(text: string): number | null {
  const n = Number(text);
  return text.trim() !== "" && Number.isInteger(n) && n >= 1 && n <= MOST_CLIPS ? n : null;
}

/** true när fältet har något som inte är ett VOD-id. Ett tomt fält är inte fel. */
const badVod = ({ vod }: EfterliknaFields) => vod.trim() !== "" && !VOD_ID.test(vod.trim());

/** Det som skickas när fälten är rätt ifyllda, annars null. */
function efterliknaBody(fields: EfterliknaFields): EfterliknaBody | null {
  const vod_id = fields.vod.trim();
  const max = parseMax(fields.max);
  if (!VOD_ID.test(vod_id)) return null;
  if (!fields.format) return null;
  return max === null ? null : { vod_id, format: fields.format, max, game: fields.game.trim() || null };
}

/** Hur många klipp som blev klara och hur många moment som inte gick att skära. */
function numbersText(job: EfterliknaJob): string {
  const clips = job.made === 1 ? "clip" : "clips";
  const moments = job.uncut === 1 ? "moment" : "moments";
  return `${job.made} ${clips} made, ${job.uncut} ${moments} could not be cut.`;
}

/** Efterlikna: formuläret och det senaste jobbet. error är felet från starten. */
export function Recreate(props: {
  id: string;
  busy: Busy;
  blocked: boolean;
  job?: EfterliknaJob | null;
  error: string | null;
  onStart: (body: EfterliknaBody) => Promise<boolean>;
}) {
  return (
    <Section
      id="recreate"
      title="Recreate viral moments"
      hint="Makes your own clips of the most viewed viral moments in a VOD, in a viral format. The VOD must be downloaded and transcribed, and its viral clips found. Nothing is posted: the clips wait in To review."
    >
      <div className={`${CARD} space-y-3`}>
        <EfterliknaForm id={props.id} busy={props.busy} blocked={props.blocked} onStart={props.onStart} />
        <EfterliknaStatus job={props.job} error={props.error} />
      </div>
    </Section>
  );
}

/** Listan med format. Ett format som kampanjen inte tillåter går inte att välja. */
function FormatSelect({ formats, value, onPick }: { formats: FormatChoice[]; value: string; onPick: (name: string) => void }) {
  return (
    <NativeSelect value={value} onChange={(e) => onPick(e.target.value)} className="w-64">
      {formats.map((f) => (
        <option key={f.name} value={f.name} disabled={f.blocked}>
          {f.blocked ? `${f.title} (needs a headline)` : f.title}
        </option>
      ))}
    </NativeSelect>
  );
}

/** VOD, format, högst antal klipp och spelet. Förvalt är det första formatet som kampanjen tillåter, och 5 klipp.
 * Spelet är valfritt och blir en hashtag i klippens caption. */
function EfterliknaForm({
  id,
  busy,
  blocked,
  onStart,
}: {
  id: string;
  busy: Busy;
  blocked: boolean;
  onStart: (body: EfterliknaBody) => Promise<boolean>;
}) {
  const { formats, error } = useFormats(id);
  const [vod, setVod] = useState("");
  const [picked, setPicked] = useState("");
  const [max, setMax] = useState("5");
  const [game, setGame] = useState("");
  const firstAllowed = formats.find((f) => !f.blocked)?.name ?? "";
  const fields = { vod, format: picked || firstAllowed, max, game };
  const body = efterliknaBody(fields);

  if (error) return <Alert>The formats could not be loaded. {error}</Alert>;
  return (
    <form
      className="flex flex-wrap items-end gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        if (body && !blocked) void onStart(body);
      }}
    >
      <label className="block space-y-1">
        <span className="block text-[13px] text-muted-foreground">VOD ID</span>
        <Input value={vod} onChange={(e) => setVod(e.target.value)} placeholder="2925991945" className="w-44" aria-invalid={badVod(fields)} />
      </label>
      <label className="block space-y-1">
        <span className="block text-[13px] text-muted-foreground">Format</span>
        <FormatSelect formats={formats} value={fields.format} onPick={setPicked} />
      </label>
      <label className="block space-y-1">
        <span className="block text-[13px] text-muted-foreground">Max clips</span>
        <Input value={max} onChange={(e) => setMax(e.target.value)} inputMode="numeric" className="w-24" aria-invalid={parseMax(max) === null} />
      </label>
      <label className="block space-y-1">
        <span className="block text-[13px] text-muted-foreground">Game (optional)</span>
        <Input value={game} onChange={(e) => setGame(e.target.value)} placeholder="Arc Raiders" maxLength={80} className="w-44" />
      </label>
      <Button type="submit" disabled={blocked || !body}>
        {busy === "efterlikna" && <Loader2 className="animate-spin" aria-hidden />}
        Make clips
      </Button>
    </form>
  );
}

/** Det senaste efterlikna-jobbet: arbetar, klart med antal klipp, eller felet. error är felet från starten. */
function EfterliknaStatus({ job, error }: { job?: EfterliknaJob | null; error: string | null }) {
  if (error) return <Alert>{error}</Alert>;
  if (!job) return null;
  const from = `VOD ${job.vod_id} in the format ${job.title}`;
  if (job.state === "running") {
    return (
      <p role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
        <Loader2 className="size-4 shrink-0 animate-spin" aria-hidden /> Making clips from {from}… Cutting and rendering
        can take several minutes.
      </p>
    );
  }
  const numbers = numbersText(job);
  if (job.state === "error") {
    return (
      <Alert>
        The job for {from} stopped: {job.error} {numbers}
      </Alert>
    );
  }
  return (
    <p role="status" className="text-sm">
      Done with {from}: {numbers}{" "}
      {job.made > 0 && (
        <Link href="/queue?tab=granska" className="underline underline-offset-4">
          Open To review
        </Link>
      )}
    </p>
  );
}
