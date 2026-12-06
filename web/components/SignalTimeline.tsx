"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { Play, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { hms, playState, SOURCE_COLOR, SOURCE_LABEL, timeAt, timelineLayout, type PickBox, type Timeline } from "@/lib/timeline";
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

/** An AI pick in the drawing. With onPlay it is a button: a click, Enter or space plays from its start. */
function PickRect({ pick: p, active, onHover, onPlay }: { pick: PickBox; active: boolean; onHover: (on: boolean) => void; onPlay?: () => void }) {
  const play = onPlay && ((e: React.SyntheticEvent) => {
    e.stopPropagation(); // not also the click on the drawing behind it
    e.preventDefault();
    onPlay();
  });
  return (
    <rect
      x={p.x}
      y={0}
      width={p.width}
      height={PLOT_H}
      rx={3}
      fill={active ? "rgba(124,92,255,.38)" : "rgba(124,92,255,.2)"}
      stroke="#7c5cff"
      vectorEffect="non-scaling-stroke"
      className="cursor-pointer"
      tabIndex={0}
      role={play ? "button" : undefined}
      aria-label={play ? `Play ${p.title || "pick"} from ${p.time}` : `${p.title}, ${p.time}`}
      onClick={play}
      onKeyDown={play && ((e) => (e.key === "Enter" || e.key === " ") && play(e))}
      onMouseEnter={() => onHover(true)}
      onMouseLeave={() => onHover(false)}
      onFocus={() => onHover(true)}
      onBlur={() => onHover(false)}
    />
  );
}

/** A thin line and the time where the mouse is over the drawing. */
function CursorLine({ share, duration }: { share: number; duration: number }) {
  return (
    <div className="pointer-events-none absolute bottom-[18px] top-[22px] w-px bg-foreground/60" style={{ left: `${share * 100}%` }}>
      <span className="absolute -top-5 left-1 rounded bg-panel px-1 text-[11px] tabular-nums text-foreground">{hms(share * duration)}</span>
    </div>
  );
}

/** The SVG drawing: chat area, audio line, hype dots, viewer clip marks, AI picks and the h:mm axis. */
export function TimelineChart({ data, onPlay }: { data: Timeline; onPlay?: OnPlay }) {
  const layout = useMemo(() => timelineLayout(data, { width: W, height: PLOT_H }), [data]);
  const [hover, setHover] = useState<number | null>(null);
  // The mouse over the drawing, as a share 0..1 of its width. Only when the timeline can play.
  const [cursor, setCursor] = useState<number | null>(null);
  const shown = hover != null ? layout.picks[hover] : null;
  // The drawing is stretched (preserveAspectRatio="none"), so the point is read from its box on screen.
  const share = (e: React.MouseEvent<SVGSVGElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    return timeAt(e.clientX - box.left, box.width, 1);
  };
  const playPick = (i: number) => onPlay?.(data.picks[i].start_s, data.picks[i].title || "Untitled pick");
  return (
    <div className="relative">
      <svg
        viewBox={`0 0 ${W} ${H}`}
        preserveAspectRatio="none"
        className={cn("h-[190px] w-full overflow-visible md:h-[210px]", onPlay && "cursor-pointer")}
        role={onPlay ? "group" : "img"}
        aria-label={`Signal timeline with ${data.picks.length} AI picks${onPlay ? ". Click to play the VOD from that time" : ""}`}
        onClick={onPlay && ((e) => onPlay(share(e) * data.duration_s, "VOD"))}
        onMouseMove={onPlay && ((e) => setCursor(share(e)))}
        onMouseLeave={onPlay && (() => setCursor(null))}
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
          {layout.chatArea && <path d={layout.chatArea} fill="url(#chat-fill)" />}
          {layout.chatLine && <path d={layout.chatLine} fill="none" stroke="#7c5cff" strokeWidth={2} vectorEffect="non-scaling-stroke" />}
          {layout.audioLine && (
            <path d={layout.audioLine} fill="none" stroke="#38bdf8" strokeWidth={1.25} opacity={0.7} vectorEffect="non-scaling-stroke" />
          )}
          {layout.picks.map((p, i) => (
            <PickRect
              key={i}
              pick={p}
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
      <div className="pointer-events-none absolute inset-x-0 top-0 h-[22px]">
        {layout.picks.map((p, i) => (
          <span
            key={i}
            className={cn(
              "absolute top-0.5 hidden max-w-[22%] truncate text-[11px] text-[#c9b6ff]",
              p.showLabel && "sm:block",
              hover != null && hover !== i && "opacity-40"
            )}
            style={p.anchor === "start" ? { left: `${(p.x / W) * 100}%` } : { right: `${100 - ((p.x + p.width) / W) * 100}%` }}
          >
            {p.title}
          </span>
        ))}
      </div>
      <div className="pointer-events-none absolute inset-x-0 bottom-0 h-[18px] text-[11px] text-muted-foreground tabular-nums">
        {layout.ticks.map((t, i) => (
          <span
            key={t.label}
            className={cn("absolute", i > 0 && "-translate-x-1/2", i % 2 === 1 && "hidden sm:inline")}
            style={{ left: `${(t.x / W) * 100}%` }}
          >
            {t.label}
          </span>
        ))}
      </div>
      {cursor != null && <CursorLine share={cursor} duration={data.duration_s} />}
      {shown && (
        <div
          role="tooltip"
          className="pointer-events-none absolute top-6 z-10 max-w-[260px] rounded-lg border border-line bg-panel px-3 py-2 text-xs shadow-lg"
          style={
            shown.anchor === "start"
              ? { left: `${(shown.x / W) * 100}%` }
              : { right: `${100 - ((shown.x + shown.width) / W) * 100}%` }
          }
        >
          <p className="font-semibold text-foreground">{shown.title || "Untitled pick"}</p>
          <p className="mt-0.5 text-muted-foreground tabular-nums">{shown.time}</p>
        </div>
      )}
    </div>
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
        {top.map((c, i) => {
          const total = Object.values(c.breakdown).reduce((a, b) => a + b, 0) || 1;
          return (
            <li key={i} className="grid grid-cols-[64px_minmax(0,1fr)_40px] items-center gap-3 border-t border-line py-2 text-[13px]">
              {onPlay ? (
                <Button
                  variant="ghost"
                  size="xs"
                  className="justify-start px-1 tabular-nums text-muted-foreground"
                  aria-label={`Play the VOD from ${hms(c.start_s)}`}
                  onClick={() => onPlay(c.start_s, "Candidate")}
                >
                  <Play aria-hidden />
                  {hms((c.start_s + c.end_s) / 2)}
                </Button>
              ) : (
                <span className="text-muted-foreground tabular-nums">{hms((c.start_s + c.end_s) / 2)}</span>
              )}
              <div className="min-w-0">
                <p className="truncate text-xs text-muted-foreground">
                  {c.sources.map((s) => SOURCE_LABEL[s] ?? s).join(" · ")}
                </p>
                <div className="mt-1 flex h-2 overflow-hidden rounded-full bg-line" style={{ width: `${Math.max(8, c.score)}%` }}>
                  {Object.entries(c.breakdown).map(([source, n]) => (
                    <i key={source} style={{ width: `${(n / total) * 100}%`, background: SOURCE_COLOR[source] ?? "#9a9aa6" }} />
                  ))}
                </div>
              </div>
              <b className="text-right tabular-nums">{Math.round(c.score)}</b>
            </li>
          );
        })}
      </ul>
    </div>
  );
}

/** The VOD under the timeline. A new click seeks in the same element instead of making a new player. */
function Player({ src, at, onClose }: { src: string; at: PlayAt; onClose: () => void }) {
  const ref = useRef<HTMLVideoElement>(null);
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
          <span className="font-semibold">{at.title}</span>
          <span className="ml-2 text-muted-foreground tabular-nums">{hms(at.t)}</span>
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
        aria-label={`The VOD, from ${hms(at.t)}`}
        className="aspect-video w-full max-w-3xl rounded-xl bg-black"
      />
    </div>
  );
}

/**
 * The signal timeline for a run. Hidden while it loads and when the run has no saved signals (404), for
 * example a run from before the timeline. Any other error shows a short text.
 */
export function SignalTimeline({ runId }: { runId: number }) {
  const [data, setData] = useState<Timeline | null>(null);
  const [missing, setMissing] = useState<string | null>(null);
  const [playing, setPlaying] = useState<PlayAt | null>(null);
  useEffect(() => {
    // A new run: the last run's timeline goes, and a late answer for it is ignored.
    let alive = true;
    setData(null);
    setMissing(null);
    setPlaying(null);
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
