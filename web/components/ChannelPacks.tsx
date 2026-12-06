"use client";

import { useCallback, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { NativeSelect } from "@/components/ui/native-select";
import { api } from "@/lib/api";
import { dateText } from "@/lib/today";
import { todayApi, type ChannelPack, type ChannelPackBody, type PackPlatform } from "@/lib/todayApi";

const PLATFORMS: { id: PackPlatform; label: string; required: boolean }[] = [
  { id: "youtube", label: "YouTube", required: true },
  { id: "tiktok", label: "TikTok", required: false },
  { id: "instagram", label: "Instagram", required: false },
];

type Option = { id: string; name: string };
type Options = Record<PackPlatform, Option[]>;

interface Form {
  name: string;
  post_time: string;
  youtube: string;
  tiktok: string;
  instagram: string;
  youtube_start: string;
  tiktok_start: string;
  instagram_start: string;
}

const EMPTY: Form = { name: "", post_time: "", youtube: "", tiktok: "", instagram: "", youtube_start: "", tiktok_start: "", instagram_start: "" };

const formOf = (p: ChannelPack): Form => ({
  name: p.name,
  post_time: p.post_time,
  youtube: p.youtube,
  tiktok: p.tiktok ?? "",
  instagram: p.instagram ?? "",
  youtube_start: p.youtube_start ?? "",
  tiktok_start: p.tiktok_start ?? "",
  instagram_start: p.instagram_start ?? "",
});

/** Tomma fält blir null. Ett tomt startdatum skickas inte, så att servern sätter i dag eller behåller det som finns. */
function bodyOf(f: Form): Omit<ChannelPackBody, "profile"> {
  const body: Omit<ChannelPackBody, "profile"> = { name: f.name.trim(), youtube: f.youtube, tiktok: f.tiktok || null, instagram: f.instagram || null };
  if (f.post_time) body.post_time = f.post_time;
  for (const p of PLATFORMS) {
    const start = f[`${p.id}_start`];
    if (start && f[p.id]) body[`${p.id}_start`] = start;
  }
  return body;
}

/** Kopplade konton per plattform. Ett konto som inte går att läsa ger en tom lista, inte ett fel. */
async function loadOptions(): Promise<Options> {
  const [accounts, instagram] = await Promise.all([api.campaign.accounts().catch(() => null), api.campaign.instagram.status().catch(() => null)]);
  const connected = (list?: { id: string; name: string; connected: boolean }[]) => (list ?? []).filter((a) => a.connected).map(({ id, name }) => ({ id, name }));
  return {
    youtube: connected(accounts?.youtube_shorts),
    tiktok: connected(accounts?.tiktok),
    instagram: (instagram?.accounts ?? []).filter((a) => a.connected).map((a) => ({ id: a.ig_user_id, name: a.username ? `@${a.username}` : a.name ?? a.ig_user_id })),
  };
}

function PackForm({ form, options, pack, busy, onChange, onSave, onCancel }: {
  form: Form;
  options: Options;
  pack: ChannelPack | null;
  busy: boolean;
  onChange: (f: Form) => void;
  onSave: () => void;
  onCancel: () => void;
}) {
  const set = (key: keyof Form) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => onChange({ ...form, [key]: e.target.value });
  // Ett nytt konto börjar om: startdatumet töms, så att servern sätter i dag.
  const setAccount = (platform: PackPlatform) => (e: React.ChangeEvent<HTMLSelectElement>) =>
    onChange({ ...form, [platform]: e.target.value, [`${platform}_start`]: "" });
  // Ett konto som paketet redan har men som inte längre är kopplat syns ändå, så att formuläret inte tömmer det.
  const choices = (platform: PackPlatform): Option[] => {
    const current = pack?.accounts.find((a) => a.platform === platform);
    const list = options[platform];
    return current && !list.some((o) => o.id === current.account) ? [...list, { id: current.account, name: `${current.label} (not connected)` }] : list;
  };
  return (
    <form
      className="space-y-3 rounded-lg border border-line bg-panel p-4 text-sm"
      onSubmit={(e) => {
        e.preventDefault();
        onSave();
      }}
    >
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="space-y-1">
          <span className="text-muted-foreground">Name</span>
          <Input value={form.name} onChange={set("name")} required placeholder="Main channels" />
        </label>
        <label className="space-y-1">
          <span className="text-muted-foreground">YouTube time (Swedish time)</span>
          <Input type="time" value={form.post_time} onChange={set("post_time")} />
          <span className="block text-xs text-muted-foreground">Empty: the app picks 11:00, 14:00, 17:00 or 20:00. TikTok posts 3 h later, Instagram 5 h later.</span>
        </label>
      </div>
      {PLATFORMS.map((p) => (
        <div key={p.id} className="grid gap-3 sm:grid-cols-2">
          <label className="space-y-1">
            <span className="text-muted-foreground">
              {p.label}
              {p.required ? " (required)" : ""}
            </span>
            <NativeSelect value={form[p.id]} onChange={setAccount(p.id)} required={p.required}>
              <option value="">{p.required ? "Choose a channel" : "None"}</option>
              {choices(p.id).map((o) => (
                <option key={o.id} value={o.id}>
                  {o.name}
                </option>
              ))}
            </NativeSelect>
            {choices(p.id).length === 0 && <span className="block text-xs text-muted-foreground">No connected {p.label} account. Connect one in Settings.</span>}
          </label>
          <label className="space-y-1">
            <span className="text-muted-foreground">{p.label} start date</span>
            <Input type="date" value={form[`${p.id}_start`]} onChange={set(`${p.id}_start`)} disabled={!form[p.id]} />
            <span className="block text-xs text-muted-foreground">Empty: today. Use an earlier date for an old account.</span>
          </label>
        </div>
      ))}
      <div className="flex gap-2">
        <Button type="submit" disabled={busy}>
          {busy ? "Saving…" : pack ? "Save pack" : "Add pack"}
        </Button>
        <Button type="button" variant="outline" onClick={onCancel} disabled={busy}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

/** Kampanjens kanalpaket: ett YouTube-konto och valfritt TikTok och Instagram, med uppvärmning per konto. */
export function ChannelPacks({ profile }: { profile: string }) {
  const [packs, setPacks] = useState<ChannelPack[] | null>(null);
  const [options, setOptions] = useState<Options>({ youtube: [], tiktok: [], instagram: [] });
  const [error, setError] = useState<string | null>(null);
  // null: inget formulär. "new": nytt paket. Ett tal: paketet som ändras.
  const [editing, setEditing] = useState<"new" | number | null>(null);
  const [form, setForm] = useState<Form>(EMPTY);
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    todayApi
      .packs(profile)
      .then((r) => setPacks(r.packs))
      .catch((err) => setError(err instanceof Error ? err.message : "Could not load the channel packs"));
  }, [profile]);

  useEffect(() => {
    load();
    loadOptions().then(setOptions);
  }, [load]);

  const editedPack = typeof editing === "number" ? (packs?.find((p) => p.id === editing) ?? null) : null;

  function open(pack: ChannelPack | null) {
    setError(null);
    setEditing(pack ? pack.id : "new");
    setForm(pack ? formOf(pack) : EMPTY);
  }

  async function run(action: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await action();
      setEditing(null);
      load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "The server could not save the channel pack");
    } finally {
      setBusy(false);
    }
  }

  const save = () =>
    run(() => (editedPack ? todayApi.changePack(editedPack.id, bodyOf(form)) : todayApi.addPack({ profile, ...bodyOf(form) })));

  function remove(pack: ChannelPack) {
    if (!window.confirm(`Delete the channel pack ${pack.name}? Posts that are already scheduled stay.`)) return;
    run(() => todayApi.deletePack(pack.id));
  }

  return (
    <section aria-label="Channel packs" className="max-w-[760px] space-y-4">
      <div>
        <h2 className="text-lg font-semibold">Channel packs</h2>
        <p className="text-sm text-muted-foreground">
          A pack is one YouTube channel, and if you want a TikTok and an Instagram account. The app plans clips per pack up to the campaign's posting.channel_max_per_day, 1 a day by default. A new
          account warms up first: YouTube is ready the same day, TikTok the day after and Instagram after 5 days.
        </p>
      </div>
      {error && (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      )}
      {packs === null && !error && <p className="text-sm text-muted-foreground">Loading channel packs…</p>}
      {packs?.length === 0 && editing === null && <p className="text-sm text-muted-foreground">No channel packs yet.</p>}
      <ul className="space-y-3">
        {packs?.map((pack) =>
          editing === pack.id ? (
            <li key={pack.id}>
              <PackForm form={form} options={options} pack={pack} busy={busy} onChange={setForm} onSave={save} onCancel={() => setEditing(null)} />
            </li>
          ) : (
            <li key={pack.id} className="rounded-lg border border-line bg-panel p-4 text-sm" data-pack={pack.id}>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="font-medium">
                  {pack.name} · {pack.post_time}
                </span>
                <div className="flex gap-2">
                  <Button size="sm" variant="outline" onClick={() => open(pack)} disabled={busy}>
                    Edit
                  </Button>
                  <Button size="sm" variant="outline" onClick={() => remove(pack)} disabled={busy}>
                    Delete
                  </Button>
                </div>
              </div>
              <ul className="mt-2 space-y-0.5 text-muted-foreground">
                {pack.accounts.map((a) => (
                  <li key={a.platform}>
                    {PLATFORMS.find((p) => p.id === a.platform)?.label ?? a.platform} {a.label}: started {dateText(a.start)}, ready {dateText(a.ready_on)}
                    {a.ready ? "" : ` · Warming up until ${dateText(a.ready_on)}`}
                  </li>
                ))}
              </ul>
            </li>
          )
        )}
      </ul>
      {editing === "new" ? (
        <PackForm form={form} options={options} pack={null} busy={busy} onChange={setForm} onSave={save} onCancel={() => setEditing(null)} />
      ) : (
        <Button variant="outline" onClick={() => open(null)} disabled={busy || packs === null}>
          Add channel pack
        </Button>
      )}
    </section>
  );
}
