"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { CheckCircle2, Loader2, Plus, XCircle } from "lucide-react";
import { Button, buttonVariants } from "@/components/ui/button";
import { CopyButton } from "@/components/CopyButton";
import { api } from "@/lib/api";
import { DEMO, DEMO_OFF } from "@/lib/demo";
import { instagramName, loggedIn, loginExpiry } from "@/lib/instagram";
import { cn } from "@/lib/utils";
import type { InstagramAccount, InstagramStatus } from "@/lib/types";

/** Svaret efter inloggningen hos Meta: ok, eller fel med en orsak. */
interface LoginCallback {
  result: string;
  reason: string;
}

function ConnectButton() {
  // Demoläget har ingen server att logga in mot.
  if (DEMO) {
    return (
      <Button className="h-9" disabled title={DEMO_OFF}>
        <Plus aria-hidden />
        Connect Instagram
      </Button>
    );
  }
  // Samma flik: Meta leder tillbaka till Inställningar efter inloggningen.
  return (
    <a href={api.campaign.instagram.connectUrl} className={buttonVariants({ className: "h-9" })}>
      <Plus aria-hidden />
      Connect Instagram
    </a>
  );
}

/** Adressen som ska stå i Meta-appen, med en knapp som kopierar den. */
function RedirectAddress({ uri }: { uri: string }) {
  return (
    <span className="mt-1.5 flex flex-wrap items-center gap-2">
      <code className="rounded-md border border-line bg-background px-2 py-1 text-[13px] break-all">{uri}</code>
      <CopyButton text={uri} label="Copy" />
    </span>
  );
}

function Avatar({ account: a }: { account: InstagramAccount }) {
  if (a.avatar_url) {
    // eslint-disable-next-line @next/next/no-img-element -- kontots bild från Instagram.
    return <img src={a.avatar_url} alt="" className="size-10 shrink-0 rounded-full object-cover" />;
  }
  return (
    <div className="grid size-10 shrink-0 place-items-center rounded-full bg-line text-sm font-semibold text-muted-foreground uppercase">
      {instagramName(a).replace(/^@/, "").slice(0, 1)}
    </div>
  );
}

/** Connected och när inloggningen går ut, eller Sign in again när den har gått ut. */
function LoginLine({ account: a }: { account: InstagramAccount }) {
  // Klockan läses en gång när raden visas; datumet ändras inte medan sidan är öppen.
  const [now] = useState(() => Date.now());
  if (!loggedIn(a)) {
    return (
      <p className="text-[13px]">
        <span className="text-bad">The login has expired.</span>{" "}
        <a href={api.campaign.instagram.connectUrl} className="font-medium text-bad underline underline-offset-4">
          Sign in again
        </a>
      </p>
    );
  }
  const expiry = loginExpiry(a.expires_at, now);
  return (
    <p className="text-[13px]">
      <span className="text-good">Connected</span>
      {expiry && <span className={cn("ml-1.5", expiry.soon ? "text-warn" : "text-muted-foreground")}>{expiry.text}</span>}
    </p>
  );
}

/** @username, namnet, Facebook-sidan och läget för inloggningen. */
function AccountText({ account: a }: { account: InstagramAccount }) {
  const both = !!a.username && !!a.name;
  return (
    <div className="min-w-0 flex-1">
      <p className="truncate font-medium">
        {instagramName(a)}
        {both && <span className="ml-1.5 font-normal text-muted-foreground">{a.name}</span>}
      </p>
      {a.page_name && <p className="truncate text-[13px] text-muted-foreground">Facebook Page: {a.page_name}</p>}
      <LoginLine account={a} />
    </div>
  );
}

/** Koppla från kontot. Servern svarar med det nya läget. */
function useDisconnect(account: InstagramAccount, onDisconnected: (status: InstagramStatus) => void) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function disconnect() {
    setBusy(true);
    setError(null);
    try {
      onDisconnected(await api.campaign.instagram.disconnect(account.ig_user_id));
    } catch (err) {
      setError(err instanceof Error ? err.message : `Could not disconnect ${instagramName(account)}`);
      setBusy(false);
    }
  }

  return { busy, error, disconnect };
}

function DisconnectConfirm({ name, busy, onYes, onCancel }: { name: string; busy: boolean; onYes: () => void; onCancel: () => void }) {
  return (
    <div className="mt-2.5 flex flex-wrap items-center gap-2 rounded-lg border border-[#4d1d1d] bg-[#1c0f10] px-3 py-2 text-sm">
      <span className="mr-auto text-[#fca5a5]">Disconnect {name}?</span>
      <Button variant="destructive" className="h-8" disabled={busy} onClick={onYes}>
        {busy && <Loader2 className="animate-spin" aria-hidden />}
        Yes, disconnect
      </Button>
      <Button variant="ghost" className="h-8" disabled={busy} onClick={onCancel}>
        Cancel
      </Button>
    </div>
  );
}

function AccountRow({ account: a, onDisconnected }: { account: InstagramAccount; onDisconnected: (status: InstagramStatus) => void }) {
  const [confirm, setConfirm] = useState(false);
  const { busy, error, disconnect } = useDisconnect(a, onDisconnected);

  return (
    <li data-account={a.ig_user_id} className="py-3">
      <div className="flex flex-wrap items-center gap-3">
        <Avatar account={a} />
        <AccountText account={a} />
        {!confirm && (
          <Button variant="outline" className="h-8" onClick={() => setConfirm(true)}>
            Disconnect
          </Button>
        )}
      </div>
      {confirm && <DisconnectConfirm name={instagramName(a)} busy={busy} onYes={disconnect} onCancel={() => setConfirm(false)} />}
      {error && (
        <p role="alert" className="mt-2 text-sm text-bad">
          {error}
        </p>
      )}
    </li>
  );
}

/** ?instagram=ok eller ?instagram=fel&orsak= från serverns callback. Läses en gång, så att raden står kvar när frågan tas bort. */
function useLoginCallback() {
  const [callback, setCallback] = useState<LoginCallback | null>(null);
  useEffect(() => {
    const url = new URL(window.location.href);
    const result = url.searchParams.get("instagram");
    if (!result) return;
    setCallback({ result, reason: url.searchParams.get("orsak") ?? "" });
    url.searchParams.delete("instagram");
    url.searchParams.delete("orsak");
    window.history.replaceState(null, "", url.pathname + url.search + url.hash);
  }, []);
  return callback;
}

/** Läget från servern. refresh ändras när Instagram-nycklarna sparas, så att läget läses om. */
function useStatus(refresh?: string) {
  const [status, setStatus] = useState<InstagramStatus | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    api.campaign.instagram
      .status()
      .then((s) => {
        setStatus(s);
        setError(null);
      })
      .catch((err) => setError(err instanceof Error ? err.message : "Could not load the Instagram status"));
  }, []);

  useEffect(load, [load, refresh]);

  return { status, setStatus, error };
}

function LoginResult({ callback }: { callback: LoginCallback }) {
  if (callback.result === "ok") {
    return (
      <p role="status" className="mt-2 flex items-center gap-2 rounded-lg border border-[#174a2a] bg-[#0d1a12] px-3 py-2 text-good">
        <CheckCircle2 className="size-4 shrink-0" aria-hidden />
        Instagram is connected.
      </p>
    );
  }
  if (callback.result !== "fel") return null;
  return (
    <p role="alert" className="mt-2 flex items-center gap-2 rounded-lg border border-[#4d1d1d] bg-[#1c0f10] px-3 py-2 text-[#fca5a5]">
      <XCircle className="size-4 shrink-0" aria-hidden />
      Instagram was not connected: {callback.reason || "unknown error"}
    </p>
  );
}

/** App ID och App secret saknas. redirect är tom hos en server utan adressen i svaret: då visas ingen tom ruta. */
function NotConfigured({ redirect }: { redirect: string }) {
  return (
    <div className="mt-2">
      <p>Instagram is not set up. App ID and App secret are missing. Paste them above and press Save.</p>
      {redirect && (
        <>
          <p className="mt-2 text-muted-foreground">Add this redirect address in the Meta app:</p>
          <RedirectAddress uri={redirect} />
        </>
      )}
    </div>
  );
}

function AccountList({ accounts, onDisconnected }: { accounts: InstagramAccount[]; onDisconnected: (status: InstagramStatus) => void }) {
  if (accounts.length === 0) {
    return (
      <div className="mt-2 rounded-xl border border-dashed border-line px-4 py-5 text-center">
        <p className="text-muted-foreground">No Instagram accounts are connected yet.</p>
        <div className="mt-3">
          <ConnectButton />
        </div>
      </div>
    );
  }
  return (
    <>
      <ul className="divide-y divide-line">
        {accounts.map((a) => (
          <AccountRow key={a.ig_user_id} account={a} onDisconnected={onDisconnected} />
        ))}
      </ul>
      <div className="mt-2">
        <ConnectButton />
      </div>
    </>
  );
}

/** Inställt: kontona, knappen för att koppla, och adressen till Meta-appen hopfälld. */
function Configured({ status, onDisconnected }: { status: InstagramStatus; onDisconnected: (status: InstagramStatus) => void }) {
  return (
    <>
      <AccountList accounts={status.accounts} onDisconnected={onDisconnected} />
      <p className="mt-3 text-xs text-muted-foreground">The login lasts about 60 days. Then Sign in again shows next to the account.</p>
      {status.redirect_uri && (
        <details className="mt-2">
          <summary className="cursor-pointer text-muted-foreground select-none hover:text-foreground">
            Redirect address for the Meta app
          </summary>
          <RedirectAddress uri={status.redirect_uri} />
        </details>
      )}
    </>
  );
}

/** Det som visas under rubriken: laddar, ej inställt eller inställt. Ett fel står ovanför. */
function StatusBody({ status, failed, onDisconnected }: {
  status: InstagramStatus | null;
  failed: boolean;
  onDisconnected: (status: InstagramStatus) => void;
}) {
  if (status?.configured) return <Configured status={status} onDisconnected={onDisconnected} />;
  if (status) return <NotConfigured redirect={status.redirect_uri} />;
  return failed ? null : <p className="mt-2 text-muted-foreground">Loading the Instagram status…</p>;
}

/** Instagram-kontona, så att godkända klipp kan postas som Reels. */
export function InstagramCard({ refresh }: { /** Ändras när Instagram-nycklarna sparas, så att läget läses om. */ refresh?: string }) {
  const callback = useLoginCallback();
  const { status, setStatus, error } = useStatus(refresh);
  const ref = useRef<HTMLElement>(null);

  useEffect(() => {
    if (!callback) return;
    if (status || error) ref.current?.scrollIntoView({ block: "center" }); // kortet ligger långt ner
  }, [callback, status, error]);

  return (
    <section ref={ref} aria-label="Instagram accounts" className="mt-5 border-t border-line pt-4 text-sm">
      <h3 className="font-semibold">Accounts</h3>
      <p className="mt-1 text-muted-foreground">
        You need a professional Instagram account (Business or Creator) that is connected to a Facebook Page.
      </p>
      {callback && <LoginResult callback={callback} />}
      {error && (
        <p role="alert" className="mt-2 text-bad">
          {error}
        </p>
      )}
      <StatusBody status={status} failed={!!error} onDisconnected={setStatus} />
    </section>
  );
}
