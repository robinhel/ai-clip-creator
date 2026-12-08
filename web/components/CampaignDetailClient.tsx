"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { AlertTriangle, ExternalLink } from "lucide-react";
import { CampaignChat, type ChatProfile } from "@/components/CampaignChat";
import { CampaignChecklist } from "@/components/CampaignChecklist";
import { checklist } from "@/lib/checklist";
import { CampaignExampleClips } from "@/components/CampaignExampleClips";
import { CampaignFacecam } from "@/components/CampaignFacecam";
import { CampaignOverlay } from "@/components/CampaignOverlay";
import { CampaignMaterial } from "@/components/CampaignMaterial";
import { CampaignRules } from "@/components/CampaignRules";
import { CampaignSettingsForm } from "@/components/CampaignSettingsForm";
import { CampaignTaste } from "@/components/CampaignTaste";
import { CampaignYaml } from "@/components/CampaignYaml";
import { ChannelPacks } from "@/components/ChannelPacks";
import { NewClipBox } from "@/components/NewClipBox";
import { MissingKeys, ProblemFix, ReadyBadge, keyProblems, lengthText, ownProblems, sourceText } from "@/components/CampaignsClient";
import { api } from "@/lib/api";
import { NO_CAMPAIGN } from "@/lib/campaignName";
import type { CampaignProfileDetail, ConnectedAccounts, MaterialItem } from "@/lib/types";

/** Kampanjens delar, var och en en egen sida i sidomenyn. id:t är de gamla flikarnas. */
export const SECTIONS = {
  skapa: { label: "Create clips", href: "/create" },
  smak: { label: "Learning", href: "/learning" },
  material: { label: "Material", href: "/material" },
  installningar: { label: "Campaign setup", href: "/setup" },
} as const;
export type Section = keyof typeof SECTIONS;

/** Underflikarna i Campaign setup. id:t står kvar från de gamla flikarna, så att gamla länkar fungerar. */
const PARTS = [
  { id: "oversikt", label: "Overview" },
  { id: "overlay", label: "Overlay" },
  { id: "facecam", label: "Facecam" },
  { id: "paket", label: "Channel packs" },
  { id: "profil", label: "Advanced (YAML)" },
] as const;
type Part = (typeof PARTS)[number]["id"];
export const isPart = (value?: string): value is Part => PARTS.some((p) => p.id === value);

// Problem som checklistan redan visar.
const IN_CHECKLIST = ["The overlay image is missing", "Facecam and game boxes"];

const LEAVE = "You have unsaved changes. Do you want to leave them?";

// shortcut: General har ingen profil att hämta, så chatten får bara de fält den läser (name, channel, formats,
// search_default_scope, chat_problem). Byt mot en riktig profil om servern börjar svara för _ingen.
const GENERAL_PROFILE: ChatProfile = { name: NO_CAMPAIGN, channel: "", formats: [], chat_problem: null };

/** En del av den valda kampanjen: rubriken, checklistan och delens innehåll. */
export function CampaignDetailClient({ id, section: tab, part: partParam, chat, created, twitchWarning }: {
  id: string;
  section: Section;
  part?: string;
  chat?: number;
  /** Kampanjen skapades nyss (?skapad=1). */
  created?: boolean;
  /** Twitch svarade inte när kampanjen skapades (?varning=twitch). */
  twitchWarning?: boolean;
}) {
  const router = useRouter();
  const [profile, setProfile] = useState<CampaignProfileDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  // Ställ in, Avancerat (YAML) och Facecam säger till när de har osparade ändringar.
  const [dirty, setDirty] = useState(false);
  // Materialet används av Skapa klipp och Material.
  const [material, setMaterial] = useState<MaterialItem[] | null>(null);
  const [materialError, setMaterialError] = useState<string | null>(null);
  // Kontona används av checklistan och formuläret i Ställ in.
  const [accounts, setAccounts] = useState<ConnectedAccounts | null>(null);
  const [accountsError, setAccountsError] = useState<string | null>(null);
  useEffect(() => {
    api.campaign
      .material(id)
      .then(setMaterial)
      .catch((err) => setMaterialError(err instanceof Error ? err.message : "Could not load the material"));
    api.campaign
      .accounts()
      .then(setAccounts)
      .catch((err) => setAccountsError(err instanceof Error ? err.message : "Could not load the accounts"));
  }, [id]);

  const part: Part = isPart(partParam) ? partParam : "oversikt";
  const camera = profile?.facecam?.camera ?? true;

  // Länkar med #ankare (till exempel #lankar från checklistan) rullar fram fältet när delen har ritats.
  useEffect(() => {
    if (!profile || !window.location.hash) return;
    const target = document.getElementById(window.location.hash.slice(1));
    target?.scrollIntoView({ block: "start" });
  }, [profile, tab, part]);

  // Fråga innan osparade ändringar försvinner: när fliken stängs eller laddas om och vid klick på en länk.
  useEffect(() => {
    if (!dirty) return;
    function onUnload(e: BeforeUnloadEvent) {
      e.preventDefault();
      e.returnValue = "";
    }
    function onClick(e: MouseEvent) {
      const link = (e.target as Element | null)?.closest?.("a[href]") as HTMLAnchorElement | null;
      if (!link || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || link.target === "_blank") return;
      // En länk till ett fält på samma sida lämnar inget.
      if (link.pathname === window.location.pathname && link.search === window.location.search && link.hash) return;
      if (window.confirm(LEAVE)) {
        window.removeEventListener("beforeunload", onUnload); // användaren har redan svarat
      } else {
        // Före Next.js länkhantering, som lyssnar längre ner i trädet.
        e.preventDefault();
        e.stopPropagation();
      }
    }
    window.addEventListener("beforeunload", onUnload);
    document.addEventListener("click", onClick, true);
    return () => {
      window.removeEventListener("beforeunload", onUnload);
      document.removeEventListener("click", onClick, true);
    };
  }, [dirty]);

  function openPart(nextPart: Part) {
    if (nextPart === part || (dirty && !window.confirm(LEAVE))) return;
    // ?kampanj= visar en avstängd kampanj utan att välja den. Den ska följa med när fliken byts.
    const kampanj = new URLSearchParams(window.location.search).get("kampanj");
    router.replace(`/setup?del=${nextPart}${kampanj ? `&kampanj=${encodeURIComponent(kampanj)}` : ""}`, { scroll: false });
  }

  function openChat(chatId?: number) {
    router.replace(`/create${chatId ? `?chatt=${chatId}` : ""}`, { scroll: false });
  }

  function load() {
    if (id === NO_CAMPAIGN) return; // General har ingen kampanjprofil (API:t svarar 404)
    api.campaign.profile
      .get(id)
      .then(setProfile)
      .catch((err) => setError(err instanceof Error ? err.message : "Could not load the campaign"));
  }
  useEffect(load, [id]);

  if (id === NO_CAMPAIGN) {
    // General har bara Create clips här. Learning är GeneralLearning; de andra delarna leder till /create.
    return (
      <main className="w-full max-w-[1180px] px-6 py-9 md:px-11">
        <h1 className="text-3xl font-bold tracking-tight">Create clips</h1>
        <p className="mt-1.5 text-muted-foreground">
          General: make clips without a campaign. The clips use the General settings (forbidden words, overlay, caption
          style) under{" "}
          <Link href="/settings#general" className="underline underline-offset-4 hover:text-foreground">
            Settings
          </Link>
          .
        </p>
        <div className="mt-7" />
        <NewClipBox campaign={NO_CAMPAIGN} />
        <h2 className="mt-10 mb-3 text-lg font-semibold">Chat</h2>
        <CampaignChat profile={GENERAL_PROFILE} material={material} chatId={chat} onOpen={openChat} />
      </main>
    );
  }

  if (!profile) {
    return (
      <main className="w-full max-w-[1180px] space-y-3 px-6 py-9 md:px-11">
        {error ? (
          <>
            <p role="alert" className="text-bad">{error}</p>
            <Link href="/campaigns" className="text-sm text-muted-foreground underline underline-offset-4 hover:text-foreground">
              To all campaigns
            </Link>
          </>
        ) : (
          <p className="text-sm text-muted-foreground">Loading the campaign…</p>
        )}
      </main>
    );
  }

  const problems = ownProblems(profile).filter((p) => !IN_CHECKLIST.some((start) => p.startsWith(start)));
  const parts = PARTS.filter((p) => p.id !== "facecam" || camera);

  return (
    <main className="w-full max-w-[1180px] px-6 py-9 md:px-11">
      <p className="text-sm text-muted-foreground">{SECTIONS[tab].label}</p>
      <div className="mt-1 flex flex-wrap items-center gap-3">
        <h1 className="text-3xl font-bold tracking-tight">{profile.streamer}</h1>
        <ReadyBadge profile={profile} />
      </div>
      <p className="mt-1.5 text-muted-foreground">{profile.campaign}</p>
      {/* Kampanjens egen sida på Content Rewards, ett klick bort från alla flikar. */}
      <p className="mt-1.5 text-sm">
        {profile.links.content_rewards ? (
          <a
            href={profile.links.content_rewards}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1.5 font-medium text-foreground underline underline-offset-4 hover:text-brand"
          >
            Open the campaign on Content Rewards
            <ExternalLink className="size-3.5 shrink-0" aria-hidden />
          </a>
        ) : (
          <Link
            href="/setup?del=oversikt#lankar"
            className="text-muted-foreground underline underline-offset-4 hover:text-foreground"
          >
            Add the link to the campaign
          </Link>
        )}
      </p>
      <p className="mt-1 text-sm text-muted-foreground">
        Source: {sourceText(profile)}. {lengthText(profile)}
      </p>

      <MissingKeys problems={keyProblems(profile)} className="mt-4 max-w-[760px]" />
      {twitchWarning && profile.channel && (
        <p role="status" className="mt-4 flex max-w-[760px] gap-2 rounded-lg border border-[#5a4416] bg-[#1b160b] px-3 py-2 text-sm text-warn">
          <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden />
          <span>
            Twitch did not answer when the campaign was created. Check that the channel exists:{" "}
            <a href={`https://www.twitch.tv/${profile.channel}`} target="_blank" rel="noreferrer" className="font-medium underline underline-offset-4">
              twitch.tv/{profile.channel}
            </a>
          </span>
        </p>
      )}
      <CampaignChecklist items={checklist(profile, accounts)} created={created} />

      {problems.length > 0 && (
        <ul className="mt-4 max-w-[760px] space-y-1.5 text-sm">
          {problems.map((problem) => (
            <li key={problem} className="flex gap-2 rounded-lg border border-[#5a4416] bg-[#1b160b] px-3 py-2 text-warn">
              <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden />
              <span>
                {problem}
                <ProblemFix id={profile.name} problem={problem} />
              </span>
            </li>
          ))}
        </ul>
      )}
      <div className="mt-7" />

      {tab === "skapa" && (
        <>
          <NewClipBox campaign={profile.name} />
          <h2 className="mt-10 mb-3 text-lg font-semibold">Chat</h2>
          <CampaignChat profile={profile} material={material} chatId={chat} onOpen={openChat} />
        </>
      )}
      {tab === "smak" && <CampaignTaste key={profile.name} id={profile.name} genre={profile.genre ?? null} />}
      {tab === "material" && (
        <>
          <h2 className="mb-3 text-lg font-semibold">Example clips</h2>
          <CampaignExampleClips id={profile.name} link={profile.links.content_rewards} />
          <div className="mt-10">
            <CampaignMaterial profile={profile} material={material} error={materialError} />
          </div>
        </>
      )}
      {tab === "installningar" && (
        <>
          {/* Två rader på smal skärm, så att ingen del göms. */}
          <div role="tablist" aria-label="Campaign setup" className="mb-6 flex flex-wrap gap-1.5 text-sm">
            {parts.map((p) => (
              <button
                key={p.id}
                role="tab"
                aria-selected={part === p.id}
                onClick={() => openPart(p.id)}
                className="rounded-[9px] border border-line px-3 py-1.5 whitespace-nowrap text-muted-foreground hover:text-foreground aria-selected:border-[#3a3a44] aria-selected:bg-panel aria-selected:text-foreground"
              >
                {p.label}
              </button>
            ))}
          </div>
          {part === "oversikt" && (
            // Reglerna står bredvid formuläret bara när båda får plats. Annars överst, så att formulärets fält är breda.
            <div className="grid gap-6 2xl:grid-cols-[minmax(0,1fr)_340px] 2xl:gap-8">
              <div className="max-w-[760px] 2xl:sticky 2xl:top-20 2xl:order-last 2xl:max-w-none 2xl:self-start">
                <CampaignRules profile={profile} />
              </div>
              <CampaignSettingsForm
                profile={profile}
                accounts={accounts}
                accountsError={accountsError}
                onSaved={setProfile}
                onDirty={setDirty}
              />
            </div>
          )}
          {part === "overlay" && <CampaignOverlay profile={profile} onUpdate={setProfile} />}
          {part === "facecam" &&
            (camera ? (
              <CampaignFacecam id={profile.name} channel={profile.channel} onSaved={load} onDirty={setDirty} />
            ) : (
              <p className="text-sm text-muted-foreground">The campaign has no camera. The clips only show the picture from the video.</p>
            ))}
          {part === "paket" && <ChannelPacks profile={profile.name} />}
          {part === "profil" && <CampaignYaml id={profile.name} onUpdate={setProfile} onDirty={setDirty} />}
        </>
      )}
    </main>
  );
}
