"use client";

import { useEffect, useState } from "react";
import { Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { generalApi, splitList, type GeneralSettings as Settings } from "@/lib/generalApi";
import { cn } from "@/lib/utils";

const field = "w-full rounded-lg border border-line bg-background px-3 py-2 text-sm outline-none focus:border-brand";
const errorText = (err: unknown, fallback: string) => (err instanceof Error ? err.message : fallback);

/** Settings, delen General (beslut 33): förbjudna ord, overlay och caption-stil för klipp utan kampanj. */
export function GeneralSettings() {
  const [saved, setSaved] = useState<Settings | null>(null);
  const [words, setWords] = useState("");
  const [overlay, setOverlay] = useState(false);
  const [template, setTemplate] = useState("");
  const [hashtags, setHashtags] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);

  function show(s: Settings) {
    setSaved(s);
    setWords(s.forbidden_words.join(", "));
    setOverlay(s.overlay.required);
    setTemplate(s.caption.template);
    setHashtags(s.caption.hashtags.join(" "));
  }

  useEffect(() => {
    generalApi
      .settings()
      .then(show)
      .catch((err) => setError(errorText(err, "Could not load the General settings")));
  }, []);

  // apply: uppladdningen byter bara filen, så att osparade fält står kvar.
  async function run(call: () => Promise<Settings>, fallback: string, apply: (s: Settings) => void = show) {
    setBusy(true);
    setError(null);
    setDone(false);
    try {
      apply(await call());
      setDone(true);
    } catch (err) {
      setError(errorText(err, fallback));
    } finally {
      setBusy(false);
    }
  }

  const save = () =>
    run(
      () =>
        generalApi.save({
          forbidden_words: splitList(words),
          // Backend: av sparar null, på kräver General-bilden (finns den inte svarar backend 400).
          overlay: { required: overlay, file: overlay ? "overlays/_ingen.png" : null },
          caption: { template, hashtags: splitList(hashtags, true) },
        }),
      "Could not save the General settings"
    );

  return (
    <section id="general" aria-labelledby="general-rubrik" className="mt-4 scroll-mt-24 rounded-2xl border border-line bg-panel p-5">
      <h2 id="general-rubrik" className="text-lg font-semibold">
        General
      </h2>
      <p className="mt-0.5 max-w-[640px] text-sm text-muted-foreground">Used when you make clips in General, without a campaign.</p>
      {!saved && !error && <p className="mt-3 text-sm text-muted-foreground">Loading…</p>}
      {saved && (
        <div className="mt-4 grid max-w-[760px] gap-5">
          <label className="grid gap-1 text-sm">
            <span className="font-medium">Forbidden words</span>
            <span className="text-xs text-muted-foreground">
              Clips with these words in the caption are stopped. Separate them with commas.
            </span>
            <input value={words} onChange={(e) => setWords(e.target.value)} placeholder="gambling, casino, promo code" className={field} />
          </label>

          <div className="grid gap-2 text-sm">
            <div className="flex items-start justify-between gap-4">
              <div>
                <span id="general-overlay" className="font-medium">
                  Overlay
                </span>
                <p className="text-xs text-muted-foreground">The image over the clip. {saved.overlay.file ? `File: ${saved.overlay.file}` : "No image yet. Upload a 1080x1920 image."}</p>
              </div>
              <button
                type="button"
                role="switch"
                aria-checked={overlay}
                aria-labelledby="general-overlay"
                disabled={busy}
                onClick={() => setOverlay(!overlay)}
                className="mt-1 shrink-0 disabled:opacity-60"
              >
                <span className={cn("flex h-6 w-11 items-center rounded-full border px-0.5 transition-colors", overlay ? "border-brand bg-brand" : "border-line bg-[#1c1c22]")}>
                  <span className={cn("size-4.5 rounded-full bg-white transition-transform", overlay && "translate-x-5")} />
                </span>
              </button>
            </div>
            {overlay && (
              <label className="grid gap-1 text-xs text-muted-foreground">
                Upload an overlay image (PNG)
                <input
                  type="file"
                  accept="image/png"
                  disabled={busy}
                  onChange={(e) => {
                    const file = e.target.files?.[0];
                    e.target.value = "";
                    if (file) run(() => generalApi.overlay(file), "Could not upload the overlay", setSaved);
                  }}
                  className="text-sm text-foreground"
                />
              </label>
            )}
          </div>

          <div className="grid gap-3 text-sm">
            <div>
              <span className="font-medium">Caption style</span>
              <p className="text-xs text-muted-foreground">The template for the post text, and the hashtags.</p>
            </div>
            <label className="grid gap-1 text-xs text-muted-foreground">
              Template
              <textarea rows={3} value={template} onChange={(e) => setTemplate(e.target.value)} className={field} />
            </label>
            <label className="grid gap-1 text-xs text-muted-foreground">
              Hashtags
              <input value={hashtags} onChange={(e) => setHashtags(e.target.value)} placeholder="#gaming #fyp" className={field} />
            </label>
          </div>

          <div className="flex items-center gap-3">
            <Button onClick={save} disabled={busy}>
              {busy && <Loader2 className="animate-spin" aria-hidden />}
              Save
            </Button>
            {done && !busy && (
              <span role="status" className="text-sm text-good">
                Saved.
              </span>
            )}
          </div>
        </div>
      )}
      {error && (
        <p role="alert" className="mt-3 rounded-lg border border-[#4d1d1d] bg-[#1c0f10] px-3 py-2 text-sm text-[#fca5a5]">
          {error}
        </p>
      )}
    </section>
  );
}
