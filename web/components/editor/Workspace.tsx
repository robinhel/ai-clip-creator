"use client";

import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { AlertTriangle, ArrowLeft, Camera, CheckCircle2, Loader2, Pause, Play, Redo2, Undo2, X, XCircle } from "lucide-react";
import { Button } from "@/components/ui/button";
import { api, editFrameUrl, editSourceUrl, finishRecipe, getEdit, saveRecipe } from "@/lib/api";
import {
  adviceAfterSave,
  clipDuration,
  cutWords,
  historyReducer,
  newHistory,
  type Preset,
  type PresetList,
  type Recipe,
  type Rule,
  type RuleCheck,
  type TextTrack,
} from "@/lib/recipe";
import type { CampaignClip } from "@/lib/types";
import { cn } from "@/lib/utils";
import { CaptionsPanel, withPreset } from "./CaptionsPanel";
import { fmtTime, splitTrack } from "./editorMath";
import { EffectsNotice, EffectsPanel, useEffects } from "./EffectsPanel";
import { SelectField } from "./fields";
import { AdvicePanel, Inspector, RulesPanel } from "./Inspector";
import { LayoutPanel } from "./LayoutPanel";
import { MediaPanel } from "./MediaPanel";
import { MusicPanel } from "./MusicPanel";
import { TRACKS_MAX } from "./panelMath";
import { Stage } from "./Stage";
import { TemplatesPanel } from "./TemplatesPanel";
import { TextPanel } from "./TextPanel";
import { Timeline } from "./Timeline";
import { TranscriptPanel } from "./TranscriptPanel";
import type { Selection, Tab, Zone } from "./types";
import { useBackgrounds } from "./useBackgrounds";
import { usePlayer } from "./usePlayer";

const SAVE_DELAY_MS = 600;

const TABS: { id: Tab; label: string }[] = [
  { id: "transcript", label: "Transcript" },
  { id: "captions", label: "Captions" },
  { id: "text", label: "Text" },
  { id: "templates", label: "Templates" },
  { id: "layout", label: "Layout" },
  { id: "music", label: "Music" },
  { id: "effects", label: "Effects" },
  { id: "media", label: "Media" },
];

/** Varför Klar lämnade klippet i To review: problemen, annars formatet eller ja-kontrollen där. */
function whyReview(clip: Pick<CampaignClip, "problems" | "format">): string[] {
  if (clip.problems.length) return clip.problems;
  if (!clip.format) return ["Choose a format for the clip in To review before you press yes."];
  return ["The clip could not be approved yet. Open it in To review to see why."];
}

interface Props {
  id: number;
  title: string;
  initial: { recipe: Recipe; check: RuleCheck; advice: string[] };
  presets: PresetList;
  /** false: kampanjen ritar ingen rubrik i bilden. */
  headlineShown: boolean;
}

/** Editorn: verktyg till vänster, bilden i mitten, inställningar och regler till höger, tidslinjen under. */
export function Workspace({ id, title, initial, presets, headlineShown }: Props) {
  const router = useRouter();
  const [history, dispatch] = useReducer(historyReducer, initial.recipe, newHistory);
  const recipe = history.present;
  const [check, setCheck] = useState(initial.check);
  const [advice, setAdvice] = useState(initial.advice);
  const [selection, setSelection] = useState<Selection>(null);
  const [tab, setTab] = useState<Tab>("transcript");
  const [zone, setZone] = useState<Zone>("tiktok");
  const [preview, setPreview] = useState<Preset | null>(null);
  // Exact frame-bilden och receptet den gjordes för. Ändras receptet visas den inte längre.
  const [shot, setFrame] = useState<{ url: string; json: string } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [rendering, setRendering] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [finished, setFinished] = useState<string[] | null>(null);
  // Kampanjtexten och overlayen när editorn öppnades, så att en borttagen går att lägga tillbaka.
  const [originals] = useState(() => initial.recipe.tracks.filter((tr) => (tr.type === "text" || tr.type === "image") && (tr.role === "campaign_text" || tr.role === "campaign_overlay")));
  const player = usePlayer(recipe);
  const backgrounds = useBackgrounds(recipe.layout.mode === "split");

  const apply = useCallback((next: Recipe, merge?: string) => dispatch({ type: "apply", recipe: next, merge }), []);

  // --- Spara (B8): PUT 600 ms efter senaste ändringen, en i taget. ---
  const json = useMemo(() => JSON.stringify(recipe), [recipe]);
  const [savedJson, setSavedJson] = useState(() => JSON.stringify(initial.recipe));
  const saved = useRef(savedJson);
  const present = useRef(recipe);
  const chain = useRef<Promise<void>>(Promise.resolve());
  useEffect(() => {
    present.current = recipe;
  }, [recipe]);

  const take = useCallback((next: Recipe) => {
    saved.current = JSON.stringify(next);
    setSavedJson(saved.current);
    present.current = next;
    dispatch({ type: "reset", recipe: next });
  }, []);

  /** true när allt är sparat efteråt. */
  const saveNow = useCallback(async (): Promise<boolean> => {
    const sent = present.current;
    if (JSON.stringify(sent) === saved.current) return true;
    setSaving(true);
    try {
      const res = await saveRecipe(id, sent, sent.version);
      setCheck(res.check);
      setAdvice((shown) => adviceAfterSave(shown, res));
      setError(null);
      const now = present.current;
      if (now === sent) take(res.recipe);
      else {
        // Ändrat under tiden: behåll ändringen med serverns version; nästa sparning normaliserar den.
        saved.current = JSON.stringify(res.recipe);
        setSavedJson(saved.current);
        const next = { ...now, version: res.recipe.version, rendered_version: res.recipe.rendered_version };
        present.current = next;
        dispatch({ type: "reset", recipe: next });
      }
      return now === sent;
    } catch (err) {
      if ((err as { status?: number }).status === 409) {
        const info = await getEdit(id).catch(() => null);
        if (info?.recipe) {
          take(info.recipe);
          if (info.check) setCheck(info.check);
          setAdvice(info.advice ?? []);
          setNotice("The clip was changed somewhere else. The editor loaded the saved version.");
        } else setError("The clip was changed somewhere else and could not be loaded again. Reload the page.");
      } else setError(err instanceof Error ? err.message : "Could not save");
      return false;
    } finally {
      setSaving(false);
    }
  }, [id, take]);

  const flush = useCallback(() => {
    const next = chain.current.then(saveNow);
    chain.current = next.then(() => undefined);
    return next;
  }, [saveNow]);
  const relNow = useRef(player.rel);
  useEffect(() => {
    relNow.current = player.rel;
  }, [player.rel]);
  const playhead = useCallback(() => relNow.current, []);
  const effects = useEffects({ recipe, apply, clipId: id, flush, current: () => present.current });
  const dirty = json !== savedJson;
  const frame = shot?.json === json ? shot.url : null;

  // En licens sparad i Music: regelpanelen hämtar kontrollen på nytt.
  const recheck = useCallback(() => {
    getEdit(id)
      .then((info) => info.check && setCheck(info.check))
      .catch(() => {});
  }, [id]);

  useEffect(() => {
    if (!dirty) return;
    const timer = setTimeout(() => void flush(), SAVE_DELAY_MS);
    return () => clearTimeout(timer);
  }, [json, dirty, flush]);

  // Det som väntar sparas när editorn stängs (tillbaka, en länk i menyn). Laddas sidan om frågar webbläsaren först.
  useEffect(() => () => void flush(), [flush]);
  useEffect(() => {
    if (!dirty) return;
    const warn = (e: BeforeUnloadEvent) => e.preventDefault();
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  async function back() {
    await flush();
    router.push("/queue?tab=redigera");
  }

  // --- Åtgärder ---
  const duration = clipDuration(recipe);

  function split() {
    const texts = recipe.tracks.filter((tr): tr is TextTrack => tr.type === "text" && !tr.role);
    const sel = selection?.kind === "track" ? texts.find((tr) => tr.id === selection.id) : undefined;
    const at = (tr: TextTrack) => (tr.start ?? 0) < player.rel && player.rel < (tr.end ?? duration);
    const track = sel && at(sel) ? sel : texts.find(at);
    if (!track || recipe.tracks.length >= TRACKS_MAX) return;
    const n = Math.max(0, ...recipe.tracks.map((tr) => Number(/^t(\d+)$/.exec(tr.id)?.[1] ?? 0))) + 1;
    const parts = splitTrack(track, player.rel, duration, `t${n}`);
    if (!parts) return;
    const i = recipe.tracks.indexOf(track);
    apply({ ...recipe, tracks: [...recipe.tracks.slice(0, i), ...parts, ...recipe.tracks.slice(i + 1)] });
    setSelection({ kind: "track", id: parts[1].id });
  }

  function remove() {
    if (selection?.kind === "words") {
      apply(cutWords(recipe, selection.indices));
      setSelection(null);
    } else if (selection?.kind === "track") {
      const track = recipe.tracks.find((tr) => tr.id === selection.id);
      const free = track?.type === "text" ? !track.role : track?.type === "music" || track?.type === "sfx" || track?.type === "media";
      if (!track || !free) return;
      apply({ ...recipe, tracks: recipe.tracks.filter((tr) => tr.id !== track.id) });
      setSelection(null);
    }
  }

  function pickRule(rule: Rule) {
    if (rule.target === "cuts") return setTab("transcript");
    const track = recipe.tracks.find((tr) => tr.id === rule.target);
    if (track) setSelection({ kind: "track", id: track.id });
    const tabs: Partial<Record<string, Tab>> = { captions: "captions", music: "music", sfx: "music", media: "media" };
    setTab(tabs[track?.type ?? ""] ?? "text");
  }

  async function done() {
    setRendering(true);
    setError(null);
    player.video.current?.pause();
    try {
      // Klar renderar det sparade receptet: inget får vänta osparat.
      if (!(await flush()) || JSON.stringify(present.current) !== saved.current) {
        setError((e) => e ?? "The latest change is not saved. Wait until it is saved and press Done again.");
        setRendering(false);
        return;
      }
      const res = await finishRecipe(id);
      if (res.moved_to === "granska") {
        setFinished(whyReview(res));
        setRendering(false);
        return;
      }
      router.push(`/queue?tab=${res.moved_to}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not render the clip");
      setRendering(false);
    }
  }

  async function exactFrame() {
    await flush();
    setFrame({ url: `${editFrameUrl(id, Math.round(player.t * 1000) / 1000, 540, 960)}&v=${present.current.version}`, json: JSON.stringify(present.current) });
  }

  // --- Kortkommandon: inte när fokus är i ett fält. ---
  const onKey = useRef<(e: KeyboardEvent) => void>(() => {});
  useEffect(() => {
    onKey.current = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement;
      if (["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName) || el.isContentEditable) return;
      const mod = e.metaKey || e.ctrlKey;
      if (mod && e.key.toLowerCase() === "z") {
        e.preventDefault();
        dispatch({ type: e.shiftKey ? "redo" : "undo" });
      } else if (mod) {
        return;
      } else if (e.key === " ") {
        e.preventDefault();
        player.toggle();
      } else if (e.key === "s" || e.key === "S") {
        e.preventDefault();
        split();
      } else if (e.key === "Delete" || e.key === "Backspace") {
        e.preventDefault();
        remove();
      } else if (e.key === "Escape") {
        setSelection(null);
      }
    };
  });
  useEffect(() => {
    const handler = (e: KeyboardEvent) => onKey.current(e);
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, []);

  // Rubriken som servern ritar: klippets titel när texten är tom, ingen när kampanjen har den avstängd (hook_text).
  const headline = recipe.tracks.find((tr): tr is TextTrack => tr.type === "text" && tr.role === "headline");
  const hook = headlineShown ? headline?.text || title : "";
  const layoutContext = { presets: presets.presets, hook };
  const shown = preview ? withPreset(recipe, preview) : recipe;
  const reds = check.rules.filter((r) => r.level === "red").length;
  const warnings = check.rules.filter((r) => r.level === "yellow").length;
  const RulesIcon = !check.ok ? XCircle : warnings ? AlertTriangle : CheckCircle2;
  const status = rendering
    ? "Rendering the clip. This can take a minute..."
    : saving
      ? "Saving..."
      : error
        ? error
        : dirty
          ? "Unsaved changes"
          : "Saved";

  return (
    <main className="flex h-[100dvh] min-h-0 flex-col">
      {/* Typsnitten från servern, samma filer som renderingen använder (B6). */}
      <style>
        {presets.fonts.map((f) => `@font-face{font-family:"${f.name}";src:url("${api.campaign.proxied(f.url)}");font-display:swap}`).join("\n")}
      </style>
      <video
        ref={player.video}
        src={editSourceUrl(id)}
        preload="auto"
        playsInline
        aria-hidden
        tabIndex={-1}
        onLoadedMetadata={() => player.seekOutput(0)}
        {...player.events}
        className="pointer-events-none absolute size-px opacity-0"
      />

      <header className="flex flex-wrap items-center gap-2 border-b border-line px-3 py-2">
        <Link
          href="/queue?tab=redigera"
          aria-label="Back to Editing"
          onClick={(e) => {
            e.preventDefault();
            void back();
          }}
          className="rounded-md p-1 outline-none hover:bg-muted focus-visible:ring-2 focus-visible:ring-brand"
        >
          <ArrowLeft className="size-4" aria-hidden />
        </Link>
        <h1 className="min-w-0 flex-1 truncate text-base font-semibold">{title}</h1>
        <Button variant="ghost" size="icon" aria-label="Undo" title="Undo (Cmd+Z)" disabled={!history.past.length} onClick={() => dispatch({ type: "undo" })}>
          <Undo2 aria-hidden />
        </Button>
        <Button variant="ghost" size="icon" aria-label="Redo" title="Redo (Cmd+Shift+Z)" disabled={!history.future.length} onClick={() => dispatch({ type: "redo" })}>
          <Redo2 aria-hidden />
        </Button>
        <span className={cn("flex items-center gap-1 rounded-md px-2 py-1 text-sm", !check.ok ? "text-bad" : warnings ? "text-warn" : "text-good")} role="status">
          <RulesIcon className="size-4" aria-hidden />
          {!check.ok ? `${reds} rule${reds === 1 ? "" : "s"} red` : warnings ? `${warnings} warning${warnings === 1 ? "" : "s"}` : "All rules green"}
        </span>
        <Button onClick={() => void done()} disabled={!check.ok || rendering || !!finished} title={check.ok ? undefined : "Fix the red rules first"}>
          {rendering && <Loader2 className="animate-spin" aria-hidden />}
          Done
        </Button>
      </header>
      <div className="flex items-center gap-3 border-b border-line px-3 py-1 text-xs text-muted-foreground" aria-live="polite">
        <span className={cn(error && !rendering && !saving && "text-[#fca5a5]")}>{status}</span>
        {notice && (
          <span className="flex items-center gap-1 text-warn">
            {notice}
            <button type="button" aria-label="Hide the message" onClick={() => setNotice(null)} className="rounded outline-none focus-visible:ring-2 focus-visible:ring-brand">
              <X className="size-3" aria-hidden />
            </button>
          </span>
        )}
      </div>

      {/* I fliken Effects visar panelen texten. */}
      <EffectsNotice recipe={recipe} {...effects} said={tab === "effects" ? null : effects.said} />

      {finished && (
        <div role="alert" className="space-y-2 border-b border-line bg-[#2a2212] px-3 py-2 text-sm">
          <p className="font-medium">The clip is rendered and in To review.</p>
          <ul className="list-disc pl-5 text-muted-foreground">
            {finished.map((why, i) => (
              <li key={`${i}-${why}`}>{why}</li>
            ))}
          </ul>
          <Button size="sm" onClick={() => router.push("/queue?tab=granska")}>
            Go to To review
          </Button>
        </div>
      )}

      <div className="grid min-h-0 flex-1 grid-cols-[320px_minmax(0,1fr)_300px] gap-3 p-3">
        <aside className="flex min-h-0 flex-col rounded-lg border border-line">
          <div role="tablist" aria-label="Tools" className="flex flex-wrap gap-1 border-b border-line p-1.5">
            {TABS.map((t) => (
              <button
                key={t.id}
                type="button"
                role="tab"
                aria-selected={tab === t.id}
                onClick={() => setTab(t.id)}
                className={cn(
                  "rounded-md px-2 py-1 text-sm outline-none focus-visible:ring-2 focus-visible:ring-brand",
                  tab === t.id ? "bg-muted text-foreground" : "text-muted-foreground hover:text-foreground"
                )}
              >
                {t.label}
              </button>
            ))}
          </div>
          <div role="tabpanel" className="min-h-0 flex-1 overflow-y-auto p-3">
            {tab === "transcript" && <TranscriptPanel recipe={recipe} rel={player.rel} selection={selection} onSelect={setSelection} apply={apply} seekRel={player.seekRel} />}
            {tab === "captions" && <CaptionsPanel id={id} recipe={recipe} presets={presets} selection={selection} apply={apply} onPreview={setPreview} />}
            {tab === "text" && <TextPanel id={id} recipe={recipe} rel={playhead} originals={originals} selection={selection} onSelect={setSelection} apply={apply} headlineShown={headlineShown} />}
            {tab === "templates" && <TemplatesPanel recipe={recipe} apply={apply} context={layoutContext} />}
            {tab === "layout" && <LayoutPanel recipe={recipe} apply={apply} video={player.video} rel={player.rel} backgrounds={backgrounds} context={layoutContext} />}
            {tab === "music" && <MusicPanel recipe={recipe} apply={apply} clipId={id} time={playhead} onLicense={recheck} />}
            {tab === "effects" && <EffectsPanel recipe={recipe} {...effects} seekRel={player.seekRel} />}
            {tab === "media" && <MediaPanel recipe={recipe} apply={apply} clipId={id} time={player.rel} />}
          </div>
        </aside>

        <section className="flex min-h-0 flex-col items-center gap-2" aria-label="Preview">
          <div className="flex min-h-0 w-full flex-1 justify-center gap-3">
            <Stage id={id} recipe={shown} t={player.t} rel={player.rel} video={player.video} selection={selection} onSelect={setSelection} apply={apply} zone={zone} hook={hook} backgrounds={backgrounds.files ?? []} />
            {frame && (
              <div className="relative aspect-[9/16] h-full max-h-full">
                {/* eslint-disable-next-line @next/next/no-img-element -- serverns exakta bildruta, en PNG som ändras med tiden. */}
                <img src={frame} alt="The exact frame from the server" className="h-full w-full rounded-lg bg-black object-contain" />
                <Button variant="secondary" size="icon-sm" aria-label="Hide the exact frame" className="absolute top-1 right-1" onClick={() => setFrame(null)}>
                  <X aria-hidden />
                </Button>
              </div>
            )}
          </div>
          <div className="flex flex-wrap items-end gap-2">
            <Button variant="outline" onClick={player.toggle} aria-label={player.playing ? "Pause" : "Play"}>
              {player.playing ? <Pause aria-hidden /> : <Play aria-hidden />}
            </Button>
            <span className="text-sm tabular-nums">
              {fmtTime(player.t)} / {fmtTime(player.length)}
            </span>
            <Button variant="outline" onClick={() => void exactFrame()}>
              <Camera aria-hidden /> Exact frame
            </Button>
            <div className="w-32">
              <SelectField
                label="Safe zone"
                value={zone}
                onChange={setZone}
                options={[
                  { value: "tiktok", label: "TikTok" },
                  { value: "reels", label: "Reels" },
                  { value: "shorts", label: "Shorts" },
                  { value: "off", label: "Off" },
                ]}
              />
            </div>
          </div>
        </section>

        <aside className="flex min-h-0 flex-col gap-3 overflow-y-auto rounded-lg border border-line p-3">
          <Inspector recipe={recipe} presets={presets} selection={selection} apply={apply} rel={player.rel} />
          <div className="border-t border-line pt-3">
            <h2 className="mb-2 text-sm font-medium">Rules</h2>
            <RulesPanel check={check} onPick={pickRule} />
            <AdvicePanel advice={advice} />
          </div>
        </aside>
      </div>

      <footer className="border-t border-line p-3">
        <Timeline id={id} recipe={recipe} rel={player.rel} apply={apply} seekRel={player.seekRel} selection={selection} onSelect={setSelection} />
        <p className="mt-1 text-[11px] text-muted-foreground">Space plays, S splits a text layer, Delete removes, Cmd+Z undoes, Cmd+Shift+Z redoes.</p>
      </footer>
    </main>
  );
}
