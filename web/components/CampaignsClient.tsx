"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { AlertTriangle, CheckCircle2, KeyRound, Plus, Trash2 } from "lucide-react";
import { ArchiveButton, CampaignArchive, DeleteCampaignDialog, DeleteResult, ErrorLine, type ArchiveProfile } from "@/components/CampaignArchive";
import { Toggle } from "@/components/CampaignSwitcher";
import { ScoutClient } from "@/components/ScoutClient";
import { Button, buttonVariants } from "@/components/ui/button";
import { api } from "@/lib/api";
import { cleanupApi, errorText, type DeleteCampaignResult } from "@/lib/cleanupApi";
import { cn } from "@/lib/utils";
import type { CampaignProfile } from "@/lib/types";

/** Vad kampanjens läge betyder för körningen. Servern skickar samma text som Kontroll (state). */
export const readyText = (p: CampaignProfile) => p.state;

/** Nycklar som saknas. */
export const keyProblems = (p: CampaignProfile) => p.key_problems;

/** Kampanjens egna problem, utan nycklarna, som visas en gång överst. */
export const ownProblems = (p: CampaignProfile) => {
  const keys = keyProblems(p);
  return p.problems.filter((problem) => !keys.includes(problem));
};

// Problem som rättas på ett annat ställe. Texten kommer från servern (campaign/profile.py och campaign/api.py).
const FIX = [
  { start: "The overlay image is missing", href: (id: string) => `/campaigns/${id}?tab=installningar&del=overlay`, label: "Upload the overlay image" },
  { start: "on_screen_text.text is empty", href: (id: string) => `/campaigns/${id}?tab=installningar&del=oversikt#caption`, label: "Write the text under Set up" },
  { start: "Facecam and game boxes", href: (id: string) => `/campaigns/${id}?tab=installningar&del=facecam`, label: "Set up the boxes" },
  { start: "The campaign has no clipsmith_config", href: (id: string) => `/campaigns/${id}?tab=installningar&del=profil`, label: "Open Advanced (YAML)" },
  { start: "Claude key", href: () => "/settings#anthropic", label: "Add the key in Settings" },
  { start: "Opper key", href: () => "/settings#opper", label: "Add the key in Settings" },
];

/** Länken till stället där problemet rättas, eller inget. */
export function ProblemFix({ id, problem }: { id: string; problem: string }) {
  const fix = FIX.find((f) => problem.startsWith(f.start));
  if (!fix) return null;
  return (
    <>
      {" "}
      {/* relative z-10: ovanför kampanjkortets länk, som täcker hela kortet. */}
      <Link href={fix.href(id)} className="relative z-10 font-medium underline underline-offset-4 hover:text-foreground">
        {fix.label}
      </Link>
    </>
  );
}

/** En rad överst om nycklar saknas, i stället för en gång per kampanj. */
export function MissingKeys({ problems, className }: { problems: string[]; className?: string }) {
  if (problems.length === 0) return null;
  const names = problems.map((p) => (p.startsWith("Opper") || p.startsWith("OPPER") ? "The Opper key" : "The Claude key"));
  return (
    <p className={cn("flex gap-2 rounded-lg border border-[#5a4416] bg-[#1b160b] px-3 py-2 text-sm text-warn", className)}>
      <KeyRound className="mt-0.5 size-4 shrink-0" aria-hidden />
      <span>
        {names.length === 1 ? `${names[0]} is missing.` : `Two keys are missing: ${names.join(" and ")}.`} Without them the app cannot
        get clips.{" "}
        <Link href={`/settings#${names[0] === "The Opper key" ? "opper" : "anthropic"}`} className="font-medium underline underline-offset-4 hover:text-foreground">
          Add {names.length === 1 ? "it" : "them"} under Settings
        </Link>
      </span>
    </p>
  );
}

export function ReadyBadge({ profile: p }: { profile: CampaignProfile }) {
  const text = readyText(p);
  return text === "Ready" ? (
    <span className="inline-flex items-center gap-1 rounded-full border border-[#174a2a] px-2.5 py-0.5 text-xs text-good">
      <CheckCircle2 className="size-3.5" aria-hidden />
      Ready
    </span>
  ) : (
    <span className="inline-flex items-center gap-1 rounded-full border border-[#5a4416] px-2.5 py-0.5 text-xs text-warn">
      <AlertTriangle className="size-3.5" aria-hidden />
      {text}
    </span>
  );
}

/** Appens klipplängd och kampanjens gräns, i en rad. */
export function lengthText(p: CampaignProfile): string {
  const app = p.clip_min_s != null && p.clip_max_s != null ? `The app clips ${p.clip_min_s}–${p.clip_max_s} s.` : "The app's clip length is unknown.";
  const allowed = p.allowed_min_s != null && p.allowed_max_s != null ? ` The campaign allows ${p.allowed_min_s}–${p.allowed_max_s} s.` : "";
  return `${app}${allowed}`;
}

/** Källan i ord: Twitch-kanalen eller egna videor. */
export const sourceText = (p: CampaignProfile) =>
  p.source === "local" || (!p.channel && p.source !== "twitch") ? "Uploads" : `twitch.tv/${p.channel}`;

const TABS = [
  { id: "mina", label: "My campaigns", href: "/campaigns" },
  { id: "nya", label: "New campaigns", href: "/campaigns?flik=nya" },
  { id: "arkiv", label: "Archive", href: "/campaigns?flik=arkiv" },
] as const;

export type CampaignsTab = (typeof TABS)[number]["id"];

export function CampaignsClient({ tab = "mina" }: { tab?: CampaignsTab }) {
  // refresh: växlaren och menyn läser kampanjerna på servern (layout.tsx) och ska visa ändringen direkt.
  const router = useRouter();
  const [profiles, setProfiles] = useState<ArchiveProfile[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<ArchiveProfile | null>(null);
  const [deleted, setDeleted] = useState<DeleteCampaignResult | null>(null);

  async function toggle(p: CampaignProfile) {
    setBusy(p.name);
    setError(null);
    try {
      const saved = await api.campaign.profile.setActive(p.name, !p.active);
      setProfiles((list) => list?.map((q) => (q.name === p.name ? { ...q, active: saved.active } : q)) ?? null);
      router.refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not change the campaign");
    } finally {
      setBusy(null);
    }
  }

  // Arkivet stänger av kampanjen. Tillbaka ur arkivet lämnar den avstängd.
  const markArchived = (name: string, archived: boolean) =>
    setProfiles((list) => list?.map((q) => (q.name === name ? { ...q, archived, active: false } : q)) ?? null);

  async function archive(p: ArchiveProfile) {
    setBusy(p.name);
    setError(null);
    try {
      await cleanupApi.setArchived(p.name, true);
      markArchived(p.name, true);
      router.refresh();
    } catch (err) {
      setError(errorText(err, "Could not archive the campaign"));
    } finally {
      setBusy(null);
    }
  }

  async function restore(p: ArchiveProfile) {
    await cleanupApi.setArchived(p.name, false);
    markArchived(p.name, false);
    router.refresh();
  }

  const mine = profiles?.filter((p) => !p.archived) ?? null;

  useEffect(() => {
    api.campaign
      .profiles()
      .then(setProfiles)
      .catch((err) => setError(err instanceof Error ? err.message : "Could not load the campaigns"));
  }, []);

  // Nycklarna gäller alla kampanjer. Visa dem en gång.
  const keys = profiles?.length ? keyProblems(profiles[0]) : [];

  return (
    <main className="w-full max-w-[1180px] px-6 py-9 md:px-11">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <h1 className="text-3xl font-bold tracking-tight">Campaigns</h1>
        <Link href="/campaigns/new" className={buttonVariants({ className: "h-9" })}>
          <Plus aria-hidden />
          New campaign
        </Link>
      </div>

      <nav aria-label="Campaigns" className="mt-5 mb-6 flex gap-1 overflow-x-auto shadow-[inset_0_-1px_0_var(--color-line)]">
        {TABS.map((t) => (
          <Link
            key={t.id}
            href={t.href}
            aria-current={tab === t.id ? "page" : undefined}
            scroll={false}
            className="shrink-0 border-b-2 border-transparent px-3 py-2 text-sm whitespace-nowrap text-muted-foreground hover:text-foreground aria-[current=page]:border-brand aria-[current=page]:text-foreground"
          >
            {t.label}
          </Link>
        ))}
      </nav>

      {tab === "nya" ? (
        <ScoutClient campaigns={mine} />
      ) : tab === "arkiv" ? (
        <>
          <ErrorLine text={error} />
          {profiles === null && !error && <p className="mt-6 text-sm text-muted-foreground">Loading the campaigns…</p>}
          {profiles && (
            <CampaignArchive
              profiles={profiles.filter((p) => p.archived)}
              onRestore={restore}
              onDeleted={(name) => {
                setProfiles((list) => list?.filter((q) => q.name !== name) ?? null);
                router.refresh();
              }}
            />
          )}
        </>
      ) : (
        <>
          <p className="max-w-[760px] text-muted-foreground">
            A campaign clips streams from a Twitch channel or uploads. A stream can only become clips for campaigns with
            the same channel. A campaign that is off can still be opened and set up. Archive an old campaign to put it
            away, or delete it for good.
          </p>
          {deleted && (
            <div className="mt-4 max-w-[760px]">
              <DeleteResult result={deleted} />
            </div>
          )}
          <MissingKeys problems={keys} className="mt-4 max-w-[760px]" />
          <div className="mt-4 max-w-[760px]">
            <ErrorLine text={error} />
          </div>
          {profiles === null && !error && <p className="mt-6 text-sm text-muted-foreground">Loading the campaigns…</p>}
          {mine?.length === 0 && (
            <p className="mt-6 rounded-2xl border border-dashed border-line px-4 py-10 text-center text-sm text-muted-foreground">
              No campaigns yet.{" "}
              <Link href="/campaigns/new" className="text-brand underline-offset-4 hover:underline">
                Create the first campaign
              </Link>{" "}
              or look under{" "}
              <Link href="/campaigns?flik=nya" className="text-brand underline-offset-4 hover:underline">
                New campaigns
              </Link>
              .
            </p>
          )}
          <div className="mt-6 grid gap-4 lg:grid-cols-2">
            {mine?.map((p) => (
              <CampaignCard
                key={p.name}
                profile={p}
                busy={busy === p.name}
                onToggle={() => toggle(p)}
                onArchive={() => archive(p)}
                onDelete={() => setDeleting(p)}
              />
            ))}
          </div>
          {deleting && (
            <DeleteCampaignDialog
              profile={deleting}
              onClose={() => setDeleting(null)}
              onDone={(result) => {
                setDeleting(null);
                setDeleted(result);
                setProfiles((list) => list?.filter((q) => q.name !== result.profile) ?? null);
                router.refresh();
              }}
            />
          )}
        </>
      )}
    </main>
  );
}

function CampaignCard({ profile: p, busy, onToggle, onArchive, onDelete }: {
  profile: CampaignProfile;
  busy: boolean;
  onToggle: () => void;
  onArchive: () => void;
  onDelete: () => void;
}) {
  const problems = ownProblems(p);
  return (
    // Hela kortet är en länk via h2-länkens ::after. Knappen ligger ovanpå, inte i länken.
    <div
      data-campaign={p.name}
      className={cn(
        "relative rounded-2xl border border-line bg-panel p-5 transition-colors hover:border-[#3a3a44] has-[a:focus-visible]:outline-2 has-[a:focus-visible]:outline-brand",
        !p.active && "self-start border-dashed bg-transparent"
      )}
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className={cn("min-w-0", !p.active && "opacity-60")}>
          <h2 className="text-lg font-semibold">
            {/* En avstängd kampanj öppnas utan att väljas: växlaren visar bara de som är igång. */}
            <Link href={p.active ? `/campaigns/${p.name}` : `/setup?kampanj=${encodeURIComponent(p.name)}`} className="outline-none after:absolute after:inset-0 after:rounded-2xl">
              {p.streamer || p.name}
            </Link>
          </h2>
          <p className="text-sm break-words text-muted-foreground">{p.campaign}</p>
        </div>
        <div className="flex items-center gap-3">
          {p.active && <ReadyBadge profile={p} />}
          {/* Av eller på. Avstängda kampanjer döljs i appen utom här. */}
          <span className="relative z-10 inline-flex items-center gap-2 text-xs text-muted-foreground">
            <Toggle on={p.active} busy={busy} onClick={onToggle} name={p.streamer || p.name} />
            {p.active ? "On" : "Off"}
          </span>
          <ArchiveButton busy={busy} onClick={onArchive} />
          <Button variant="destructive" className="relative z-10 h-8 text-[13px]" disabled={busy} onClick={onDelete}>
            <Trash2 aria-hidden />
            Delete
          </Button>
        </div>
      </div>
      {!p.active ? (
        <p className="mt-3 text-sm text-muted-foreground">Turned off. Open it to set it up without turning it on.</p>
      ) : (
        <>
          <dl className="mt-4 grid grid-cols-[auto_1fr] gap-x-6 gap-y-1.5 text-sm">
            <dt className="text-muted-foreground">Source</dt>
            <dd>{sourceText(p)}</dd>
            <dt className="text-muted-foreground">Language</dt>
            <dd>{p.language}</dd>
            <dt className="text-muted-foreground">Clip length</dt>
            <dd className="tabular-nums">{lengthText(p)}</dd>
            <dt className="text-muted-foreground">Format</dt>
            <dd>{p.formats.length ? p.formats.map((f) => f.name).join(", ") : "none"}</dd>
          </dl>
          {problems.length > 0 && (
            <ul className="mt-4 space-y-1.5 text-sm">
              {problems.map((problem) => (
                <li key={problem} className="flex gap-2 rounded-lg border border-[#5a4416] bg-[#1b160b] px-3 py-2 text-warn">
                  <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden />
                  <span>
                    {problem}
                    <ProblemFix id={p.name} problem={problem} />
                  </span>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </div>
  );
}
