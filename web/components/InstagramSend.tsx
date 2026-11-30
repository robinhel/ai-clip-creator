"use client";

import { useCallback, useEffect, useState } from "react";
import { api } from "@/lib/api";
import { CAPTION_MAX, captionLength, captionReason, instagramBusy, instagramName, limitText } from "@/lib/instagram";
import { cn } from "@/lib/utils";
import type { CampaignClip, InstagramAccount, InstagramLimit, InstagramSendBody, InstagramStatus, InstagramUpload } from "@/lib/types";

const POLL_MS = 10_000;

const field = "mt-1 w-full rounded-lg border border-line bg-background px-3 text-sm outline-none focus:border-brand";

/** Klippets senaste uppladdning till Instagram. Medan Instagram behandlar videon: läs om var 10:e sekund, också efter
 * ett misslyckat anrop. Servern publicerar själv när videon är klar, och ger upp efter 10 minuter. */
export function useInstagramUpload(clipId: number, enabled = true) {
  const [upload, setUpload] = useState<InstagramUpload | null>(null);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    if (!enabled) return;
    api.campaign.clips.instagram(clipId).then(setUpload).catch(() => {});
  }, [clipId, enabled]);

  const busy = instagramBusy(upload);
  useEffect(() => {
    if (!busy) return;
    const timer = setTimeout(() => {
      api.campaign.clips
        .instagram(clipId)
        .then((u) => u && setUpload(u))
        .catch(() => {})
        .finally(() => setTick((t) => t + 1));
    }, POLL_MS);
    return () => clearTimeout(timer);
  }, [busy, tick, clipId]);

  return { upload, setUpload };
}

/** Instagram-kontona för valen i Publicera, och en funktion som läser om dem. null innan svaret har kommit och
 * hos äldre servrar utan Instagram: då postas Reels bara för hand. */
export function useInstagramStatus() {
  const [status, setStatus] = useState<InstagramStatus | null>(null);
  const load = useCallback(() => {
    api.campaign.instagram
      .status()
      .then(setStatus)
      .catch(() => setStatus(null));
  }, []);
  return [status, load] as const;
}

/** Kontots kvot hos Instagram. null medan den läses och när anropet går fel: då visas inget, och knappen går ändå. */
function useInstagramLimit(igUserId: string) {
  const [limit, setLimit] = useState<InstagramLimit | null>(null);
  useEffect(() => {
    if (!igUserId) return;
    let live = true;
    api.campaign.instagram
      .limit(igUserId)
      .then((l) => live && setLimit(l))
      .catch(() => live && setLimit(null));
    return () => {
      live = false;
    };
  }, [igUserId]);
  // Kvoten för ett annat konto än det valda visas inte.
  return limit?.ig_user_id === igUserId ? limit : null;
}

/** Fälten och reglerna för en uppladdning till Instagram: konto och caption. */
export function useInstagramForm(clip: CampaignClip, accounts: InstagramAccount[]) {
  const [picked, setIgUserId] = useState("");
  // Det valda kontot om det är kopplat, annars det första.
  const igUserId = (accounts.find((a) => a.ig_user_id === picked) ?? accounts[0])?.ig_user_id ?? "";
  const [caption, setCaption] = useState(clip.caption ?? "");

  const reason = !igUserId ? "No Instagram account is connected." : captionReason(caption);
  // caption null: servern använder klippets egen caption.
  const body: InstagramSendBody | null = reason ? null : { ig_user_id: igUserId, caption: caption === (clip.caption ?? "") ? null : caption };

  return { igUserId, setIgUserId, caption, setCaption, reason, body };
}

/** Konto (val när flera är kopplade), kontots kvot och caption med räknare. */
export function InstagramFields({ accounts, form }: { accounts: InstagramAccount[]; form: ReturnType<typeof useInstagramForm> }) {
  const { igUserId, setIgUserId, caption, setCaption } = form;
  const limit = useInstagramLimit(igUserId);
  const account = accounts.find((a) => a.ig_user_id === igUserId);
  const quota = limit && limitText(limit);
  return (
    <>
      <div>
        {accounts.length > 1 ? (
          <label className="block">
            <span className="text-[13px] text-muted-foreground">Instagram account</span>
            <select value={igUserId} onChange={(e) => setIgUserId(e.target.value)} className={cn(field, "h-9 [&>option]:bg-panel")}>
              {accounts.map((a) => (
                <option key={a.ig_user_id} value={a.ig_user_id}>
                  {instagramName(a)}
                </option>
              ))}
            </select>
          </label>
        ) : (
          account && (
            <p className="text-sm">
              Posting to: <span className="font-semibold">{instagramName(account)}</span>
              {account.page_name && <span className="text-muted-foreground"> ({account.page_name})</span>}
            </p>
          )
        )}
        {quota && (
          <p data-instagram-limit className={cn("mt-1 text-xs", quota.full ? "text-warn" : "text-muted-foreground")}>
            {quota.text}
          </p>
        )}
      </div>

      <label className="block">
        <span className="flex justify-between text-[13px] text-muted-foreground">
          Caption
          <span className={cn("tabular-nums", captionLength(caption) > CAPTION_MAX && "text-bad")}>
            {captionLength(caption)} / {CAPTION_MAX}
          </span>
        </span>
        <textarea value={caption} onChange={(e) => setCaption(e.target.value)} rows={5} className={cn(field, "resize-y rounded-xl py-2")} />
      </label>
    </>
  );
}
