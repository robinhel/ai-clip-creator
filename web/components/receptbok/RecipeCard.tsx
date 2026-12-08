"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { ExternalLink, Loader2, Search } from "lucide-react";
import { Button } from "@/components/ui/button";
import { NativeSelect } from "@/components/ui/native-select";
import { Alert, CARD, dateText, message, num } from "@/components/learning/shared";
import { api } from "@/lib/api";
import { genreLabel } from "@/lib/genre";
import { clipCount, joined, points, recipeMessage, spanText, timeline } from "@/lib/receptbok";
import { receptbokApi } from "@/lib/receptbokApi";
import { arcName } from "@/lib/subscores";
import type { BookClip, BookPartName, BookRecipe, CampaignProfile } from "@/lib/types";

/** Ankaret för filfältet: Instagram-felet leder dit. */
export const UPLOAD_ID = "receptbok-upload";

const PART_COLOR: Record<BookPartName, string> = {
  hook: "bg-brand",
  setup: "bg-sky-500/70",
  tension: "bg-amber-500/80",
  payoff: "bg-emerald-500/80",
};

const yesNo = (b: boolean | undefined) => (b ? "yes" : "no");

/** Ett recept: titel, kampanj eller genre, konceptet, klippen och knappen Find moments. */
export function RecipeCard({ recipe, campaigns }: { recipe: BookRecipe; campaigns: CampaignProfile[] }) {
  const where = recipe.profile ?? (recipe.genre ? genreLabel(recipe.genre) : "No campaign");
  return (
    <article className={`${CARD} space-y-4`} data-recipe={recipe.id}>
      <header>
        <h3 className="text-base font-semibold">{recipe.title || "Untitled recipe"}</h3>
        <p className="text-xs text-muted-foreground">
          {where} · {dateText(recipe.created_at)} · {clipCount(recipe.clips)}
          {recipe.status === "running" && " · analysing…"}
        </p>
        {recipe.error && <Alert>{recipe.error}</Alert>}
      </header>
      {recipe.concept && (
        <div className="space-y-1 text-sm">
          <Points label="In all clips" items={points(recipe.concept.common)} />
          <Points label="Varies" items={points(recipe.concept.varies)} />
          <p>
            <span className="text-muted-foreground">Why popular:</span> {joined(recipe.concept.why_popular)}
          </p>
        </div>
      )}
      <ol className="space-y-4">
        {recipe.clips.map((clip, i) => (
          <li key={i} className="border-t border-line pt-3">
            <ClipView recipeId={recipe.id} index={i} clip={clip} />
          </li>
        ))}
      </ol>
      {recipe.status === "done" && <FindMoments recipe={recipe} campaigns={campaigns} />}
    </article>
  );
}

function Points({ label, items }: { label: string; items: string[] }) {
  return (
    <div>
      <p className="text-muted-foreground">{label}:</p>
      <ul className="list-disc space-y-0.5 pl-5">
        {items.map((t, i) => (
          <li key={i}>{t}</li>
        ))}
      </ul>
    </div>
  );
}

function Source({ clip }: { clip: BookClip }) {
  const s = clip.source;
  const views = s.views != null ? `${num.format(s.views)} views` : "views unknown";
  const name = s.title || s.url || s.filename || "Clip";
  return (
    <p className="text-sm">
      {s.url ? (
        <a href={s.url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 font-semibold hover:underline">
          {name} <ExternalLink className="size-3" aria-hidden />
        </a>
      ) : (
        <span className="font-semibold">{name}</span>
      )}
      <span className="text-muted-foreground"> · {s.platform} · {views}</span>
    </p>
  );
}

function ClipView({ recipeId, index, clip }: { recipeId: number; index: number; clip: BookClip }) {
  if (clip.error || !clip.hook) {
    return (
      <div className="space-y-1">
        <Source clip={clip} />
        <Alert>{clip.error ?? "This clip could not be analysed."}</Alert>
        {clip.source.platform === "instagram" && (
          <a href={`#${UPLOAD_ID}`} className="text-sm text-brand underline-offset-4 hover:underline">
            Upload the file instead
          </a>
        )}
      </div>
    );
  }
  const facts: [string, string][] = [
    ["Hook, picture", clip.hook.visual],
    ["Hook, sound", clip.hook.audio],
    ["Hook, text", clip.hook.text],
    ["Moment", clip.moment_type ?? ""],
    ["Arc", arcName(clip.arc) ?? clip.arc ?? "other"],
    ["Length", `${Math.round(clip.length_s ?? 0)}s`],
    ["Cuts per minute", String(clip.cuts_per_min ?? 0)],
    ["First cut", clip.first_cut_s != null ? `${clip.first_cut_s}s` : "none"],
    ["Captions", clip.caption_style ?? ""],
    ["Music", clip.music ? clip.music_mood || "yes" : "no"],
    ["Cold open", yesNo(clip.cold_open)],
  ];
  return (
    <div className="space-y-3">
      {clip.source.thumbs > 0 && (
        <div className="flex gap-2">
          {Array.from({ length: clip.source.thumbs }, (_, n) => (
            // eslint-disable-next-line @next/next/no-img-element -- små miniatyrer från servern, ingen optimering behövs.
            <img key={n} src={receptbokApi.thumbUrl(recipeId, index, n)} alt="" className="h-24 w-auto rounded-md bg-[#1f1f26] object-cover" />
          ))}
        </div>
      )}
      <Source clip={clip} />
      {clip.speech_missing && <p className="text-sm text-muted-foreground">No speech could be read.</p>}
      <Timeline clip={clip} />
      <dl className="grid gap-x-4 gap-y-1 text-sm sm:grid-cols-2">
        {facts.map(([k, v]) => (
          <div key={k}>
            <dt className="inline text-muted-foreground">{k}: </dt>
            <dd className="inline">{v || "–"}</dd>
          </div>
        ))}
      </dl>
      {!!clip.text_on_screen?.length && (
        <p className="text-sm">
          <span className="text-muted-foreground">Text on screen: </span>
          {clip.text_on_screen.map((t) => `"${t.text}" (${spanText(t.start, t.end)})`).join(", ")}
        </p>
      )}
    </div>
  );
}

/** Hook, setup, tension och payoff som en vågrät stapel, bredd efter tid, med namn och tider under. */
function Timeline({ clip }: { clip: BookClip }) {
  const parts = timeline(clip.parts ?? [], clip.length_s ?? 0);
  if (parts.length === 0) return null;
  return (
    <div>
      <div className="relative h-3 overflow-hidden rounded-full bg-line" aria-hidden>
        {parts.map((p, i) => (
          <span key={i} className={`absolute inset-y-0 ${PART_COLOR[p.part] ?? "bg-muted-foreground"}`} style={{ left: `${p.left}%`, width: `${p.width}%` }} />
        ))}
      </div>
      <ol className="mt-1.5 grid gap-x-3 gap-y-0.5 text-xs sm:grid-cols-4">
        {parts.map((p, i) => (
          <li key={i} title={p.what}>
            <span className={`mr-1 inline-block size-2 rounded-full ${PART_COLOR[p.part] ?? ""}`} aria-hidden />
            <span className="font-medium">{p.label}</span> <span className="text-muted-foreground tabular-nums">{p.time}</span>
            {p.what && <span className="block text-muted-foreground">{p.what}</span>}
          </li>
        ))}
      </ol>
    </div>
  );
}

/** Find moments with this recipe: kampanjens chatt söker i dess VOD:er med receptet som förebild. Kräver en kampanj. */
function FindMoments({ recipe, campaigns }: { recipe: BookRecipe; campaigns: CampaignProfile[] }) {
  const router = useRouter();
  const [picked, setPicked] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Kampanjerna laddas efter kortet: utan eget val gäller den första.
  const profile = recipe.profile ?? (picked || campaigns[0]?.name || "");

  async function find() {
    setBusy(true);
    setError(null);
    try {
      const chat = await api.campaign.chats.create(profile, recipeMessage(recipe), undefined, recipe.id);
      router.push(`/campaigns/${profile}?tab=skapa&chatt=${chat.id}`);
    } catch (err) {
      setError(message(err));
      setBusy(false);
    }
  }

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        {!recipe.profile && (
          <NativeSelect aria-label="Campaign to search" value={profile} onChange={(e) => setPicked(e.target.value)} className="w-56">
            {campaigns.length === 0 && <option value="">No running campaign</option>}
            {campaigns.map((c) => (
              <option key={c.name} value={c.name}>
                {c.campaign || c.name}
              </option>
            ))}
          </NativeSelect>
        )}
        <Button variant="outline" size="sm" disabled={busy || !profile} onClick={() => void find()}>
          {busy ? <Loader2 className="animate-spin" aria-hidden /> : <Search aria-hidden />}
          Find moments with this recipe
        </Button>
      </div>
      {error && <Alert>{error}</Alert>}
    </div>
  );
}
