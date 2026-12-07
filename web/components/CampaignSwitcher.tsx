"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ChevronDown, Loader2, Trash2 } from "lucide-react";
import { DeleteCampaignDialog } from "@/components/CampaignArchive";
import { api } from "@/lib/api";
import { generalApi } from "@/lib/generalApi";
import { campaignLabel, NO_CAMPAIGN } from "@/lib/campaignName";
import { runningCampaigns, setSelectedCampaign, showGeneral } from "@/lib/selectedCampaign";
import { cn } from "@/lib/utils";
import type { CampaignProfile } from "@/lib/types";

/** archived kommer från servern (del 1). Saknas fältet räknas kampanjen som inte arkiverad. */
type Profile = CampaignProfile & { archived?: boolean };

const label = (p: CampaignProfile) => p.streamer || p.name;

/** På och av för en kampanj, som en strömbrytare. Används i växlaren och på korten under Campaigns. */
export function Toggle({ on, busy, onClick, name }: { on: boolean; busy: boolean; onClick: () => void; name: string }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={`${name} running`}
      disabled={busy}
      onClick={onClick}
      className={cn(
        "relative inline-flex h-5 w-9 shrink-0 items-center rounded-full transition-colors focus-visible:outline-2 focus-visible:outline-brand disabled:opacity-50",
        on ? "bg-brand" : "bg-line"
      )}
    >
      <span className={cn("inline-block size-4 rounded-full bg-white transition-transform", on ? "translate-x-4.5" : "translate-x-0.5")} />
    </button>
  );
}

/**
 * Växlaren överst i sidomenyn (beslut 17 och 27): General överst, och under det kampanjerna som är igång.
 * Det valda är markerat. General av döljs, utom när ingen kampanj är igång.
 * Ett klick på rubriken visar General och alla kampanjer utom arkiverade, med på och av och Delete.
 */
export function CampaignSwitcher({ profiles, selected }: { profiles: Profile[] | null; selected: string }) {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [generalOn, setGeneralOn] = useState(true);
  const [deleting, setDeleting] = useState<Profile | null>(null);

  // shortcut: läses i webbläsaren, så General av syns först efter laddningen. Skicka från layout.tsx för att slippa det.
  useEffect(() => {
    generalApi
      .settings()
      .then((s) => setGeneralOn(s.active !== false))
      .catch(() => {});
  }, []);

  if (profiles === null) {
    return <p className="px-2 pb-3 text-xs text-muted-foreground">Could not load the campaigns. Is the app server running?</p>;
  }
  const running = runningCampaigns(profiles);
  const all = profiles.filter((p) => !p.archived);

  function choose(id: string) {
    if (id === selected) return;
    setSelectedCampaign(id);
    router.refresh();
  }

  function toggle(p: Profile) {
    setBusy(p.name);
    setError(null);
    // Stängs den valda av väljer servern nästa som är igång vid omladdningen.
    api.campaign.profile
      .setActive(p.name, !p.active)
      .then(() => router.refresh())
      .catch((err) => setError(err instanceof Error ? err.message : "Could not change the campaign. Try again."))
      .finally(() => setBusy(null));
  }

  function toggleGeneral() {
    setBusy(NO_CAMPAIGN);
    setError(null);
    // Är General vald och stängs av väljer servern den första kampanjen som är igång vid omladdningen.
    generalApi
      .setActive(!generalOn)
      .then((s) => {
        setGeneralOn(s.active !== false);
        router.refresh();
      })
      .catch((err) => setError(err instanceof Error ? err.message : "Could not change General. Try again."))
      .finally(() => setBusy(null));
  }

  const general = { name: NO_CAMPAIGN, label: campaignLabel(NO_CAMPAIGN) };
  const shown = [...(showGeneral(generalOn, running.length) ? [general] : []), ...running.map((p) => ({ name: p.name, label: label(p) }))];

  return (
    <section aria-label="Campaign" className="px-2 pb-2 md:px-0 md:pb-4">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
        className="flex w-full items-center gap-1.5 rounded-md px-2 py-1 text-xs font-medium tracking-wide text-muted-foreground uppercase hover:text-foreground focus-visible:outline-2 focus-visible:outline-brand"
      >
        <span className="flex-1 text-left">Working in</span>
        <ChevronDown className={cn("size-3.5 transition-transform", open && "rotate-180")} aria-hidden />
      </button>

      <ul className="mt-1 flex flex-wrap gap-1 md:flex-col">
        {shown.map((p) => (
          // max-w-full: ett långt namn kortas med … i stället för att göra raden bredare än en mobil.
          <li key={p.name} className="max-w-full">
            <button
              type="button"
              aria-pressed={p.name === selected}
              onClick={() => choose(p.name)}
              className={cn(
                "flex w-full items-center gap-2 rounded-lg border px-2.5 py-1.5 text-left text-sm transition-colors focus-visible:outline-2 focus-visible:outline-brand",
                p.name === selected
                  ? "border-brand bg-brand/10 font-medium text-foreground"
                  : "border-transparent text-muted-foreground hover:bg-panel hover:text-foreground"
              )}
            >
              <span
                className={cn("size-2 shrink-0 rounded-full", p.name === selected ? "bg-brand" : p.name === NO_CAMPAIGN ? "bg-muted-foreground" : "bg-good")}
                aria-hidden
              />
              <span className="min-w-0 truncate">{p.label}</span>
            </button>
          </li>
        ))}
      </ul>

      {open && (
        <div className="mt-2 rounded-lg border border-line bg-panel p-2">
          <p className="px-1 pb-1.5 text-xs text-muted-foreground">Turn campaigns on and off. Archived ones are under Campaigns.</p>
          <ul className="space-y-1">
            <li className="flex items-center gap-2 px-1 py-0.5 text-sm">
              <span className={cn("min-w-0 flex-1 truncate", !generalOn && "text-muted-foreground")}>{general.label}</span>
              {busy === NO_CAMPAIGN && <Loader2 className="size-3.5 animate-spin text-muted-foreground" aria-hidden />}
              <Toggle on={generalOn} busy={busy !== null} onClick={toggleGeneral} name={general.label} />
              {/* Lika bred som Delete, så att reglagen står i en rad. General kan inte raderas. */}
              <span className="size-6 shrink-0" aria-hidden />
            </li>
            {all.map((p) => (
              <li key={p.name} className="flex items-center gap-2 px-1 py-0.5 text-sm">
                <span className={cn("min-w-0 flex-1 truncate", !p.active && "text-muted-foreground")}>{label(p)}</span>
                {busy === p.name && <Loader2 className="size-3.5 animate-spin text-muted-foreground" aria-hidden />}
                <Toggle on={p.active} busy={busy !== null} onClick={() => toggle(p)} name={label(p)} />
                <button
                  type="button"
                  aria-label={`Delete ${label(p)}`}
                  title="Delete"
                  disabled={busy !== null}
                  onClick={() => setDeleting(p)}
                  className="inline-flex size-6 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-[#1c0f10] hover:text-[#fca5a5] focus-visible:outline-2 focus-visible:outline-brand disabled:opacity-50"
                >
                  <Trash2 className="size-3.5" aria-hidden />
                </button>
              </li>
            ))}
          </ul>
          {all.length === 0 && (
            <p className="px-1 text-xs text-muted-foreground">
              No campaigns yet.{" "}
              <Link href="/campaigns/new" className="underline underline-offset-4 hover:text-foreground">
                Create one
              </Link>
            </p>
          )}
          {error && (
            <p role="alert" className="mt-1.5 px-1 text-xs text-[#fca5a5]">
              {error}
            </p>
          )}
        </div>
      )}
      {/* Raderas den valda väljer servern nästa som är igång vid omladdningen (beslut 11). */}
      {deleting && (
        <DeleteCampaignDialog
          profile={deleting}
          onClose={() => setDeleting(null)}
          onDone={() => {
            setDeleting(null);
            router.refresh();
          }}
        />
      )}
    </section>
  );
}
