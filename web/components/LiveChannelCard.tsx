"use client";

import { useState } from "react";
import { Radio } from "lucide-react";
import { ModeChoice, Peaks, Problems } from "@/components/LiveWatch";
import { Button } from "@/components/ui/button";
import { channelLogin, channelStateText, errorMessage, withChannel } from "@/lib/live";
import { liveApi, type LiveMode, type LiveWatch as Watch } from "@/lib/liveApi";
import { useLiveWatches } from "@/lib/useLiveWatches";
import { DEMO } from "@/lib/demo";
import { cn } from "@/lib/utils";

/**
 * Watch live utan kampanj: Robin skriver en Twitch-kanal, och appen gör 9:16-klipp när chatten exploderar.
 * En kanal som inte bevakas längre står kvar med sina toppar, och kan slås på igen.
 */
export function LiveChannelCard() {
  const { watches: channels, setWatches: setChannels, error, setError } = useLiveWatches(null);
  const [text, setText] = useState("");
  // Kanalen som slås på eller av just nu.
  const [busy, setBusy] = useState<string | null>(null);

  function change(login: string, watching: boolean, done?: () => void, mode?: LiveMode) {
    setBusy(login);
    setError(null);
    liveApi
      .setChannelWatching(login, watching, mode)
      .then((watch) => {
        setChannels((list) => withChannel(list ?? [], watch));
        done?.();
      })
      .catch((err) => setError(errorMessage(err, "That did not work. Try again.")))
      .finally(() => setBusy(null));
  }

  function start() {
    const input = channelLogin(text);
    if ("error" in input) setError(input.error);
    else change(input.login, true, () => setText(""));
  }

  return (
    <section aria-label="Live clips from a Twitch channel" className="mx-auto mt-6 max-w-[720px] rounded-2xl border border-line bg-panel p-5">
      <h2 className="font-semibold">Live clips</h2>
      <p className="mt-1 text-sm text-muted-foreground">
        Enter a Twitch channel. When it is live and the chat explodes, the app makes 9:16 clips or shows the moments, as you choose per channel. The clips go to General.
      </p>
      <form
        className="mt-4 flex flex-wrap gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          start();
        }}
      >
        <input
          aria-label="Twitch channel"
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder={DEMO ? "nova_plays or link to the channel" : "ishowspeed or link to the channel"}
          autoComplete="off"
          spellCheck={false}
          className="h-9 min-w-0 flex-1 basis-56 rounded-lg border border-line bg-transparent px-3 text-base outline-none placeholder:text-muted-foreground focus-visible:border-brand md:text-sm"
        />
        <Button type="submit" className="h-9" disabled={busy !== null}>
          <Radio aria-hidden />
          Watch live
        </Button>
      </form>
      <Problems warning={null} error={error} />
      {channels && channels.length > 0 && (
        <ul aria-label="Watched channels" className="mt-4">
          {channels.map((w) => (
            <ChannelRow
              key={w.channel}
              watch={w}
              busy={busy === w.channel}
              onToggle={() => change(w.channel, !w.watching)}
              onMode={(mode) => change(w.channel, w.watching, undefined, mode)}
            />
          ))}
        </ul>
      )}
    </section>
  );
}

function ChannelRow({ watch, busy, onToggle, onMode }: { watch: Watch; busy: boolean; onToggle: () => void; onMode: (mode: LiveMode) => void }) {
  const live = watch.watching && watch.live;
  return (
    <li className="border-t border-line py-4 last:pb-0">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <p className="font-medium break-all">twitch.tv/{watch.channel}</p>
          <p className={cn("mt-0.5 flex items-center gap-1.5 text-sm", live ? "text-foreground" : "text-muted-foreground")}>
            {live && <span className="size-2 shrink-0 rounded-full bg-bad" aria-hidden />}
            {channelStateText(watch)}
          </p>
        </div>
        <Button variant={watch.watching ? "outline" : "default"} onClick={onToggle} disabled={busy}>
          <Radio aria-hidden />
          {watch.watching ? "Stop watching" : "Watch live"}
        </Button>
      </div>
      <ModeChoice mode={watch.mode} busy={busy} onChange={onMode} />
      <Problems warning={watch.error} error={null} />
      {(watch.watching || watch.peaks.length > 0) && <Peaks peaks={watch.peaks} />}
    </li>
  );
}
