"use client";

import { useEffect, useState } from "react";
import { ExternalLink, Loader2, RotateCw, Search, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { type Account, type AccountList, kontonApi, type Outlier } from "@/lib/kontonApi";
import { formatText, notFetched, timesText, trendText } from "./checkText";
import { useFindLike } from "./hooks";
import { Alert, CARD, dateText, Empty, FindStatus, Loading, message, num, Section, whenText } from "./shared";

/** Find like this: klippet man klickade på, och hur det går. */
type Find = { url: string | null; busy: boolean; error: string | null; start: (url: string) => void };

/** Kampanjens konton, och anropen som ändrar dem. */
function useAccounts(profileId: string) {
  const [data, setData] = useState<AccountList | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  /** Det som körs: "add", eller check: och remove: med kontots namn. */
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  /** Kontrollen svarade med det sparade, utan att läsa TikTok igen. */
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    let alive = true;
    setLoadError(null);
    kontonApi
      .list(profileId)
      .then((d) => alive && setData(d))
      .catch((err) => alive && setLoadError(message(err)));
    return () => {
      alive = false;
    };
  }, [profileId, attempt]);

  /** Ett anrop i taget. true när det gick. */
  async function act(key: string, call: () => Promise<AccountList>) {
    setBusy(key);
    setError(null);
    setSaved(false);
    try {
      setData(await call());
      return true;
    } catch (err) {
      setError(message(err));
      return false;
    } finally {
      setBusy(null);
    }
  }

  const check = (key: string, name: string) =>
    act(key, async () => {
      const next = await kontonApi.check(profileId, name);
      setSaved(notFetched(data?.accounts ?? [], next.accounts));
      return next;
    });
  const remove = (name: string) => act(`remove:${name}`, () => kontonApi.remove(profileId, name));
  const retry = () => setAttempt((n) => n + 1);
  return { data, loadError, retry, busy, error, saved, check, remove };
}

/** Andras TikTok-konton: vad som är normalt där, klippen som stack ut och formaten som går bäst.
 * Hämtar bara när du klickar. */
export function Accounts({ profileId }: { profileId: string }) {
  const { data, loadError, retry, busy, error, saved, check, remove } = useAccounts(profileId);
  const { busy: finding, error: findError, findLike } = useFindLike(profileId);
  const [clicked, setClicked] = useState<string | null>(null);
  const find: Find = {
    url: clicked,
    busy: finding !== null,
    error: findError,
    start: (url) => {
      setClicked(url);
      void findLike(url);
    },
  };
  const blocked = busy !== null || find.busy;

  return (
    <Section
      id="accounts"
      title="Accounts to learn from"
      hint="See which clips did much better than normal on a TikTok account. Free. Each account is read at most once an hour."
    >
      {!data ? (
        <Loading error={loadError} onRetry={retry} />
      ) : (
        <div className="space-y-4">
          <AddAccount suggestions={data.suggestions} busy={busy} blocked={blocked} onCheck={check} />
          <CheckStatus reading={busy !== null && !busy.startsWith("remove:")} saved={saved} error={error} />
          <AccountCards accounts={data.accounts} busy={busy} blocked={blocked} onCheck={check} onRemove={remove} find={find} />
        </div>
      )}
    </Section>
  );
}

/** Kontona som kort, eller en rad när det inte finns något än. */
export function AccountCards({ accounts, busy, blocked, onCheck, onRemove, find }: {
  accounts: Account[];
  busy: string | null;
  blocked: boolean;
  onCheck: (key: string, name: string) => void;
  onRemove: (name: string) => void;
  find: Find;
}) {
  if (accounts.length === 0) return <Empty>No accounts yet. Add an account that clips the same streamer.</Empty>;
  return (
    <ul className="grid gap-4 lg:grid-cols-2">
      {accounts.map((a) => (
        <AccountCard
          key={a.handle}
          account={a}
          busy={busy}
          blocked={blocked}
          onCheck={() => onCheck(`check:${a.handle}`, a.handle)}
          onRemove={() => onRemove(a.handle)}
          find={find}
        />
      ))}
    </ul>
  );
}

/** Hur det går med kontrollen av ett konto. */
function CheckStatus({ reading, saved, error }: { reading: boolean; saved: boolean; error: string | null }) {
  return (
    <>
      {reading && (
        <p role="status" className="flex items-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="size-4 animate-spin" aria-hidden /> Reading the account on TikTok… This takes 2 to 10 seconds.
        </p>
      )}
      {saved && (
        <p role="status" className="text-sm text-muted-foreground">
          Checked less than an hour ago. Showing the saved result.
        </p>
      )}
      {error && <Alert>{error}</Alert>}
    </>
  );
}

/** Fältet för ett nytt konto, och förslagen som knappar. */
function AddAccount({ suggestions, busy, blocked, onCheck }: {
  suggestions: string[];
  busy: string | null;
  blocked: boolean;
  onCheck: (key: string, name: string) => Promise<boolean>;
}) {
  const [account, setAccount] = useState("");
  return (
    <>
      <form
        className="flex max-w-[640px] flex-wrap items-end gap-2"
        onSubmit={async (e) => {
          e.preventDefault();
          if (await onCheck("add", account.trim())) setAccount("");
        }}
      >
        <label className="flex min-w-48 flex-1 flex-col gap-1 text-xs text-muted-foreground">
          TikTok account
          <Input value={account} onChange={(e) => setAccount(e.target.value)} placeholder="@name or a TikTok link" autoCapitalize="none" spellCheck={false} />
        </label>
        <Button type="submit" disabled={blocked || !account.trim()}>
          {busy === "add" && <Loader2 className="animate-spin" aria-hidden />}
          Check
        </Button>
      </form>
      {suggestions.length > 0 && (
        <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
          Suggestions:
          {suggestions.map((name) => (
            <Button key={name} size="sm" variant="outline" aria-label={`Check @${name}`} disabled={blocked} onClick={() => onCheck(`check:${name}`, name)}>
              {busy === `check:${name}` && <Loader2 className="animate-spin" aria-hidden />}@{name}
            </Button>
          ))}
        </div>
      )}
    </>
  );
}

/** Ett konto. Ett fel från senaste kontrollen visas ovanför det som var sparat. */
function AccountCard({ account: a, busy, blocked, onCheck, onRemove, find }: {
  account: Account;
  busy: string | null;
  blocked: boolean;
  onCheck: () => void;
  onRemove: () => void;
  find: Find;
}) {
  const icon = (key: string, Icon: typeof RotateCw) =>
    busy === `${key}:${a.handle}` ? <Loader2 className="animate-spin" aria-hidden /> : <Icon aria-hidden />;
  return (
    <li data-account={a.handle} className={`${CARD} min-w-0 space-y-3 text-sm`}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <a href={a.url} target="_blank" rel="noreferrer" className="inline-flex max-w-full items-center gap-1 font-semibold hover:underline">
            <span className="truncate">@{a.handle}</span> <ExternalLink className="size-3 shrink-0" aria-hidden />
          </a>
          <p className="text-xs text-muted-foreground">Checked {whenText(a.checked_at)}</p>
        </div>
        <div className="flex gap-2">
          <Button size="sm" variant="outline" aria-label={`Check again: @${a.handle}`} onClick={onCheck} disabled={blocked}>
            {icon("check", RotateCw)}
            Check again
          </Button>
          <Button size="sm" variant="ghost" aria-label={`Remove @${a.handle}`} onClick={onRemove} disabled={blocked}>
            {icon("remove", Trash2)}
            Remove
          </Button>
        </div>
      </div>
      {a.error && <Alert>{a.error}</Alert>}
      {a.error && a.posts > 0 && <p className="text-xs text-muted-foreground">The numbers below are from an earlier check.</p>}
      {/* Ett konto som aldrig har gått att läsa har inget mer att visa än felet. */}
      {(a.posts > 0 || !a.error) && <AccountNumbers account={a} blocked={blocked} find={find} />}
    </li>
  );
}

function AccountNumbers({ account: a, blocked, find }: { account: Account; blocked: boolean; find: Find }) {
  return (
    <>
      {a.median != null && (
        <div>
          <p className="text-2xl font-bold tabular-nums">{num.format(a.median)}</p>
          <p className="text-xs text-muted-foreground">views is normal here, from {num.format(a.mature)} posts older than 7 days</p>
        </div>
      )}
      {a.trend && <p>{trendText(a.trend)}</p>}
      {!a.enough ? (
        <Empty>Too few posts older than 7 days to compare.</Empty>
      ) : (
        <>
          {a.formats.length > 0 && (
            <div>
              <h3 className="text-[13px] font-medium">What works here</h3>
              <ul>
                {a.formats.map((f) => (
                  <li key={`${f.feature}:${f.value}`}>{formatText(f)}</li>
                ))}
              </ul>
            </div>
          )}
          <div>
            <h3 className="text-[13px] font-medium">Clips that stood out</h3>
            {a.outliers.length === 0 ? (
              <Empty>No clip got 3x normal or more.</Empty>
            ) : (
              <ol className="divide-y divide-line">
                {a.outliers.map((o) => (
                  <OutlierRow key={o.url} outlier={o} blocked={blocked} find={find} />
                ))}
              </ol>
            )}
          </div>
        </>
      )}
    </>
  );
}

function OutlierRow({ outlier: o, blocked, find }: { outlier: Outlier; blocked: boolean; find: Find }) {
  const title = o.title || "Clip without a title";
  return (
    <li className="flex flex-wrap items-center justify-between gap-2 py-3">
      <div className="min-w-0 flex-1 basis-48">
        <a href={o.url} target="_blank" rel="noreferrer" className="line-clamp-2 break-words font-medium hover:underline">
          {title}
        </a>
        <p className="text-xs text-muted-foreground tabular-nums">
          <span className="font-semibold text-foreground">{timesText(o.times)} normal</span> · {num.format(o.views)} views
          {o.length_s != null && ` · ${Math.round(o.length_s)} s`} · {dateText(o.posted_at)}
        </p>
      </div>
      <Button size="sm" variant="outline" aria-label={`Find like this: ${title}`} onClick={() => find.start(o.url)} disabled={blocked}>
        <Search aria-hidden />
        Find like this
      </Button>
      {find.url === o.url && (find.busy || find.error) && (
        <div className="basis-full">
          {find.busy && <FindStatus />}
          {find.error && <Alert>{find.error}</Alert>}
        </div>
      )}
    </li>
  );
}
