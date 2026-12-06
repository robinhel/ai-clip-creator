"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { Play, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { hms, playState, SOURCE_COLOR, SOURCE_LABEL, timeAt, timelineLayout, type PickBox, type Timeline, type TimelineCandidate, type TimelineLayout } from "@/lib/timeline";
import { cn } from "@/lib/utils";

const W = 1000;
const PLOT_H = 120;
// Room above the plot for the pick labels, and below it for hype dots, viewer clips and the time axis.
const TOP = 22;
const MARKS = 14;
const AXIS = 18;
const H = TOP + PLOT_H + MARKS + AXIS;

function Legend({ audio, chat }: { audio: boolean; chat: boolean }) {
  const items: [string, string, string?][] = [
    ["Chat density", "bg-brand"],
    ["Audio energy", "bg-sky-400"],
    ["Hype words", "bg-pink-400 rounded-full"],
    ["Viewer clips", "bg-warn"],
    ["AI pick", "bg-brand/30 border border-brand"],
  ];
  return (
    <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1.5 text-xs text-muted-foreground">
      {items.map(([label, dot]) => (
        <span
          key={label}
          className={cn(
            "flex items-center gap-1.5",
            ((label === "Audio energy" && !audio) || (label === "Chat density" && !chat)) && "line-through opacity-60"
          )}
        >
          <i className={cn("inline-block size-2.5 rounded-[3px]", dot)} aria-hidden />
          {label}
        </span>
      ))}
      {!audio && <span>No audio energy saved for this VOD.</span>}
      {!chat && <span>No chat for this video.</span>}
    </div>
  );
}

/** Where the player starts, and the text over it. A new object for every click, so the same time plays again. */
interface PlayAt {
  t: number;
  title: string;
}

/** Plays from a second, given the pick's or the point's title. */
type OnPlay = (t: number, title: string) => void;

// The smallest click area of a pick that can play, in viewBox units (1000 wide). A pick on a long VOD is only ~4.
const MIN_HIT = 12;

/** The props that make a pick a button: a click, Enter or space plays from `start`. */
function pickButton(title: string, start: number, onPlay: () => void) {
  const play = (e: React.SyntheticEvent) => {
    e.stopPropagation(); // not also the click on the drawing behind it
    e.preventDefault();
    onPlay();
  };
  return {
    className: "cursor-pointer",
    tabIndex: 0,
    role: "button",
    "aria-label": `Play ${title || "pick"} from ${hms(start)}`,
    onClick: play,
    onKeyDown: (e: React.KeyboardEvent) => (e.key === "Enter" || e.key === " ") && play(e),
  };
}

/** An AI pick in the drawing. With onPlay it is a button with a click area at least MIN_HIT wide. */
function PickRect({ pick: p, start, active, onHover, onPlay }: { pick: PickBox; start: number; active: boolean; onHover: (on: boolean) => void; onPlay?: () => void }) {
  const hit = Math.max(MIN_HIT, p.width);
  return (
    <g
      {...(onPlay ? pickButton(p.title, start, onPlay) : { "aria-label": `${p.title}, ${p.time}` })}
      onMouseEnter={() => onHover(true)}
      onMouseLeave={() => onHover(false)}
      onFocus={() => onHover(true)}
      onBlur={() => onHover(false)}
    >
      <rect
        x={p.x}
        y={0}
        width={p.width}
        height={PLOT_H}
        rx={3}
        fill={active ? "rgba(124,92,255,.38)" : "rgba(124,92,255,.2)"}
        stroke="#7c5cff"
        vectorEffect="non-scaling-stroke"
      />
      {onPlay && <rect x={p.x + p.width / 2 - hit / 2} y={0} width={hit} height={PLOT_H} fill="transparent" />}
    </g>
  );
}

/** A thin line over the plot where the mouse is, and its time in the axis row. */
function CursorLine({ t, duration }: { t: number; duration: number }) {
  const share = duration > 0 ? t / duration : 0;
  return (
    <div className="pointer-events-none absolute bottom-[18px] top-[22px] w-px bg-foreground/60" style={{ left: `${share * 100}%` }}>
      <span
        className={cn(
          "absolute top-full rounded bg-panel px-1 text-[11px] tabular-nums text-foreground",
          share > 0.9 ? "right-1" : "left-1"
        )}
      >
        {hms(t)}
      </span>
    </div>
  );
}

/**
 * The second under the mouse in the drawing, or null outside the plot (the label row above it, the marks and the
 * axis below it). The drawing is stretched (preserveAspectRatio="none"), so the point is read from its box on screen.
 */
function timeUnderMouse(e: React.MouseEvent<SVGSVGElement>, duration: number): number | null {
  const box = e.currentTarget.getBoundingClientRect();
  const y = ((e.clientY - box.top) / box.height) * H;
  if (y < TOP || y > TOP + PLOT_H) return null;
  return timeAt(e.clientX - box.left, box.width, duration);
}

/** The mouse handlers on the drawing when it can play: a click in the plot plays, and the cursor line follows. */
function plotHandlers(duration: number, onPlay: OnPlay, setCursor: (t: number | null) => void) {
  return {
    onClick: (e: React.MouseEvent<SVGSVGElement>) => {
      const t = timeUnderMouse(e, duration);
      if (t != null) onPlay(t, "");
    },
    onMouseMove: (e: React.MouseEvent<SVGSVGElement>) => setCursor(timeUnderMouse(e, duration)),
    onMouseLeave: () => setCursor(null),
  };
}

/** Where a pick's label or tooltip sits: from its left edge, or for a pick on the right, up to its right edge. */
function anchorStyle(p: PickBox): React.CSSProperties {
  return p.anchor === "start" ? { left: `${(p.x / W) * 100}%` } : { right: `${100 - ((p.x + p.width) / W) * 100}%` };
}

/** The pick's title and time, while the mouse or focus is on it. */
function PickTooltip({ pick }: { pick: PickBox }) {
  return (
    <div
      role="tooltip"
      className="pointer-events-none absolute top-6 z-10 max-w-[260px] rounded-lg border border-line bg-panel px-3 py-2 text-xs shadow-lg"
      style={anchorStyle(pick)}
    >
      <p className="font-semibold text-foreground">{pick.title || "Untitled pick"}</p>
      <p className="mt-0.5 text-muted-foreground tabular-nums">{pick.time}</p>
    </div>
  );
}

/** The h:mm labels under the drawing. Every other one is hidden on small screens. */
function AxisLabels({ ticks }: { ticks: TimelineLayout["ticks"] }) {
  return (
    <div className="pointer-events-none absolute inset-x-0 bottom-0 h-[18px] text-[11px] text-muted-foreground tabular-nums">
      {ticks.map((t, i) => (
        <span
          key={t.label}
          className={cn("absolute", i > 0 && "-translate-x-1/2", i % 2 === 1 && "hidden sm:inline")}
          style={{ left: `${(t.x / W) * 100}%` }}
        >
          {t.label}
        </span>
      ))}
    </div>
  );
}

/** The chat area and line and the audio line, each only when the VOD has it. */
function SignalPaths({ layout }: { layout: TimelineLayout }) {
  return (
    <>
      {layout.chatArea && <path d={layout.chatArea} fill="url(#chat-fill)" />}
      {layout.chatLine && <path d={layout.chatLine} fill="none" stroke="#7c5cff" strokeWidth={2} vectorEffect="non-scaling-stroke" />}
      {layout.audioLine && (
        <path d={layout.audioLine} fill="none" stroke="#38bdf8" strokeWidth={1.25} opacity={0.7} vectorEffect="non-scaling-stroke" />
      )}
    </>
  );
}

/** The pick titles above the plot. The others fade while one pick is hovered. */
function PickLabels({ picks, hover }: { picks: PickBox[]; hover: number | null }) {
  return (
    <div className="pointer-events-none absolute inset-x-0 top-0 h-[22px]">
      {picks.map((p, i) => (
        <span
          key={i}
          className={cn(
            "absolute top-0.5 hidden max-w-[22%] truncate text-[11px] text-[#c9b6ff]",
            p.showLabel && "sm:block",
            hover != null && hover !== i && "opacity-40"
          )}
          style={anchorStyle(p)}
        >
          {p.title}
        </span>
      ))}
    </div>
  );
}

/** The SVG drawing: chat area, audio line, hype dots, viewer clip marks, AI picks and the h:mm axis. */
export function TimelineChart({ data, onPlay }: { data: Timeline; onPlay?: OnPlay }) {
  const layout = useMemo(() => timelineLayout(data, { width: W, height: PLOT_H }), [data]);
  const [hover, setHover] = useState<number | null>(null);
  // The second under the mouse, while it is over the plot. Only when the timeline can play.
  const [cursor, setCursor] = useState<number | null>(null);
  const shown = hover != null ? layout.picks[hover] : null;
  const playPick = (i: number) => onPlay?.(data.picks[i].start_s, data.picks[i].title || "Untitled pick");
  return (
    <div className="relative">
      <svg
        viewBox={`0 0 ${W} ${H}`}
        preserveAspectRatio="none"
        className="h-[190px] w-full overflow-visible md:h-[210px]"
        style={{ cursor: cursor != null ? "pointer" : undefined }}
        role={onPlay ? "group" : "img"}
        aria-label={`Signal timeline with ${data.picks.length} AI picks${onPlay ? ". Click to play the VOD from that time" : ""}`}
        {...(onPlay && plotHandlers(data.duration_s, onPlay, setCursor))}
      >
        <defs>
          <linearGradient id="chat-fill" x1="0" x2="0" y1="0" y2="1">
            <stop offset="0" stopColor="#7c5cff" stopOpacity=".5" />
            <stop offset="1" stopColor="#7c5cff" stopOpacity="0" />
          </linearGradient>
        </defs>
        <g transform={`translate(0 ${TOP})`}>
          {layout.ticks.map((t) => (
            <line key={t.label} x1={t.x} x2={t.x} y1={0} y2={PLOT_H} stroke="#26262d" strokeWidth={1} vectorEffect="non-scaling-stroke" />
          ))}
          <line x1={0} x2={W} y1={PLOT_H} y2={PLOT_H} stroke="#26262d" vectorEffect="non-scaling-stroke" />
          <SignalPaths layout={layout} />
          {layout.picks.map((p, i) => (
            <PickRect
              key={i}
              pick={p}
              start={data.picks[i].start_s}
              active={hover === i}
              onHover={(on) => setHover(on ? i : null)}
              onPlay={onPlay && (() => playPick(i))}
            />
          ))}
          {layout.hype.map((x, i) => (
            <rect key={`h${i}`} x={x - 2} y={PLOT_H + 4} width={4} height={6} rx={2} fill="#f472b6" />
          ))}
          {layout.viewerClips.map((x, i) => (
            <rect key={`v${i}`} x={x - 3} y={PLOT_H + 2} width={6} height={10} rx={1.5} fill="#f5b83d" />
          ))}
        </g>
      </svg>
      {/* Text in HTML, so that it does not stretch with the drawing. */}
      <PickLabels picks={layout.picks} hover={hover} />
      <AxisLabels ticks={layout.ticks} />
      {cursor != null && <CursorLine t={cursor} duration={data.duration_s} />}
      {shown && <PickTooltip pick={shown} />}
    </div>
  );
}

/** One candidate: its start time (a play button when the VOD can play), its signals and its score. */
function CandidateRow({ c, onPlay }: { c: TimelineCandidate; onPlay?: OnPlay }) {
  const total = Object.values(c.breakdown).reduce((a, b) => a + b, 0) || 1;
  return (
    <li className="grid grid-cols-[84px_minmax(0,1fr)_40px] items-center gap-3 border-t border-line py-2 text-[13px]">
      {onPlay ? (
        <Button
          variant="ghost"
          size="xs"
          className="justify-start px-1 tabular-nums text-muted-foreground"
          aria-label={`Play the VOD from ${hms(c.start_s)}`}
          onClick={() => onPlay(c.start_s, `Candidate, score ${Math.round(c.score)}`)}
        >
          <Play aria-hidden />
          {hms(c.start_s)}
        </Button>
      ) : (
        <span className="text-muted-foreground tabular-nums">{hms((c.start_s + c.end_s) / 2)}</span>
      )}
      <div className="min-w-0">
        <p className="truncate text-xs text-muted-foreground">{c.sources.map((s) => SOURCE_LABEL[s] ?? s).join(" · ")}</p>
        <div className="mt-1 flex h-2 overflow-hidden rounded-full bg-line" style={{ width: `${Math.max(8, c.score)}%` }}>
          {Object.entries(c.breakdown).map(([source, n]) => (
            <i key={source} style={{ width: `${(n / total) * 100}%`, background: SOURCE_COLOR[source] ?? "#9a9aa6" }} />
          ))}
        </div>
      </div>
      <b className="text-right tabular-nums">{Math.round(c.score)}</b>
    </li>
  );
}

/** The top candidates and the signals that scored them, as a stacked bar. */
function Candidates({ data, onPlay }: { data: Timeline; onPlay?: OnPlay }) {
  const top = [...data.candidates].sort((a, b) => b.score - a.score).slice(0, 5);
  if (!top.length) return null;
  return (
    <div className="mt-5">
      <h3 className="mb-1 text-sm font-semibold">Top candidates, scored by the signals</h3>
      <ul>
        {top.map((c, i) => (
          <CandidateRow key={i} c={c} onPlay={onPlay} />
        ))}
      </ul>
    </div>
  );
}

/** The VOD under the timeline. A new click seeks in the same element instead of making a new player. */
function Player({ src, at, onClose }: { src: string; at: PlayAt; onClose: () => void }) {
  const ref = useRef<HTMLVideoElement>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const video = ref.current;
    if (!video) return;
    const seek = () => {
      video.currentTime = at.t;
      video.play().catch(() => {}); // the browser may block autoplay; the controls are there
    };
    // currentTime set before the metadata has loaded is lost, so wait for it the first time.
    if (video.readyState >= HTMLMediaElement.HAVE_METADATA) {
      seek();
      return;
    }
    video.addEventListener("loadedmetadata", seek, { once: true });
    return () => video.removeEventListener("loadedmetadata", seek);
  }, [at]);
  return (
    <div className="mt-4">
      <div className="mb-2 flex items-center justify-between gap-2 text-sm">
        <p className="min-w-0 truncate">
          {at.title && <span className="mr-2 font-semibold">{at.title}</span>}
          <span className="text-muted-foreground tabular-nums">{hms(at.t)}</span>
        </p>
        <Button variant="outline" size="sm" aria-label="Close player" onClick={onClose}>
          <X aria-hidden />
          Close player
        </Button>
      </div>
      <video
        ref={ref}
        src={src}
        controls
        playsInline
        preload="metadata" // without it iOS Safari may never send loadedmetadata, and the seek never happens
        aria-label={`The VOD, from ${hms(at.t)}`}
        className="aspect-video w-full max-w-3xl rounded-xl bg-black"
        onError={() => setFailed(true)}
      />
      {failed && <p className="mt-2 text-xs text-muted-foreground">The video could not be played.</p>}
    </div>
  );
}

/** The run's timeline, or the text to show when it failed. Both null while it loads and on a 404. */
function useTimeline(runId: number) {
  const [data, setData] = useState<Timeline | null>(null);
  const [missing, setMissing] = useState<string | null>(null);
  useEffect(() => {
    // A new run: the last run's timeline goes, and a late answer for it is ignored.
    let alive = true;
    setData(null);
    setMissing(null);
    api.campaign.runs
      .timeline(runId)
      .then((t) => alive && setData(t))
      .catch((err: unknown) => {
        if (!alive || (err as { status?: number } | null)?.status === 404) return;
        setMissing("The signal timeline could not be loaded. Reload the page to try again.");
      });
    return () => {
      alive = false;
    };
  }, [runId]);
  return { data, missing };
}

/**
 * The signal timeline for a run. Hidden while it loads and when the run has no saved signals (404), for
 * example a run from before the timeline. Any other error shows a short text.
 */
export function SignalTimeline({ runId }: { runId: number }) {
  const { data, missing } = useTimeline(runId);
  const [playing, setPlaying] = useState<PlayAt | null>(null);
  useEffect(() => setPlaying(null), [runId]);

  if (!data && !missing) return null;
  const state = data ? playState(data) : "off";
  const onPlay: OnPlay | undefined = state === "play" ? (t, title) => setPlaying({ t, title }) : undefined;
  return (
    <section aria-labelledby={`timeline-${runId}`} className="mt-7 rounded-2xl border border-line bg-panel p-4 md:p-5">
      <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
        <h2 id={`timeline-${runId}`} className="font-semibold">
          Signal timeline
        </h2>
        <p className="text-xs text-muted-foreground">Where the pipeline found the action, and which moments the AI picked.</p>
      </div>
      {data ? (
        <>
          <TimelineChart data={data} onPlay={onPlay} />
          {state === "gone" && (
            <p className="mt-2 text-xs text-muted-foreground">The video file is gone, so the timeline cannot play.</p>
          )}
          {playing && data.vod_id && (
            <Player src={api.campaign.materialVideoUrl(data.vod_id)} at={playing} onClose={() => setPlaying(null)} />
          )}
          <Legend audio={data.audio_energy.length > 0} chat={data.chat_density.length > 0} />
          <Candidates data={data} onPlay={onPlay} />
        </>
      ) : (
        <p className="rounded-xl border border-dashed border-line px-4 py-6 text-center text-sm text-muted-foreground">{missing}</p>
      )}
    </section>
  );
}
