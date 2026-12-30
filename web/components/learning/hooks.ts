"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { api } from "@/lib/api";
import { hasCampaign } from "@/lib/campaignName";
import type { CampaignLearning, CampaignTaste as TasteData, FormatChoice, ProfileChanges } from "@/lib/types";
import { message } from "./shared";

const POLL_MS = 5000;
const CHANGES_POLL_MS = 60_000;

/** Smaken och klippen från servern. retry laddar om efter ett fel. */
export function useTaste(id: string) {
  const [data, setData] = useState<TasteData | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let alive = true;
    setLoadError(null);
    setData(null);
    api.campaign.profile
      .taste(id)
      .then((d) => alive && setData(d))
      .catch((err) => alive && setLoadError(message(err)));
    return () => {
      alive = false;
    };
  }, [id, attempt]);

  // Ett bakgrundsjobb (länk eller analys) körs: läs smaken var 5:e sekund tills det är klart.
  const running = data?.running ?? false;
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => {
      api.campaign.profile
        .taste(id)
        .then(setData)
        .catch(() => undefined); // nästa varv försöker igen
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [id, running]);

  return { data, setData, loadError, retry: () => setAttempt((n) => n + 1) };
}

/** Det appen har lärt sig och hur det går. tasteUpdated är null tills smaken har laddats, så att /learning hämtas
 * en gång vid laddning. Laddas om när smaken ändras (updated), till exempel efter Analyse. reload efter ett förslag
 * eller Ångra. */
export function useLearning(id: string, tasteUpdated: string | null) {
  const [learning, setLearning] = useState<CampaignLearning | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  // En annan kampanj: visa inte den förra kampanjens siffror.
  useEffect(() => setLearning(null), [id]);

  useEffect(() => {
    if (tasteUpdated === null) return;
    let alive = true;
    setError(null);
    api.campaign.profile
      .learning(id)
      .then((d) => alive && setLearning(d))
      .catch((err) => alive && setError(message(err)));
    return () => {
      alive = false;
    };
  }, [id, tasteUpdated, attempt]);

  return { learning, error, reload: () => setAttempt((n) => n + 1) };
}

/** Appens ändringar. Laddas som /learning: en gång när smaken har laddats och igen när den ändras. reload efter Ångra. */
export function useChanges(id: string, tasteUpdated: string | null) {
  const [changes, setChanges] = useState<ProfileChanges | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => setChanges(null), [id]);

  useEffect(() => {
    if (tasteUpdated === null) return;
    let alive = true;
    setError(null);
    api.campaign.profile
      .changes(id)
      .then((d) => alive && setChanges(d))
      .catch((err) => alive && setError(message(err)));
    return () => {
      alive = false;
    };
  }, [id, tasteUpdated, attempt]);

  // En runda kan spara ändringar medan fliken är öppen: läs listan var 60:e sekund.
  useEffect(() => {
    if (tasteUpdated === null) return;
    const timer = setInterval(() => {
      api.campaign.profile
        .changes(id)
        .then((data) => {
          setChanges(data);
          setError(null);
        })
        .catch(() => undefined); // nästa varv försöker igen
    }, CHANGES_POLL_MS);
    return () => clearInterval(timer);
  }, [id, tasteUpdated]);

  return { changes, error, reload: () => setAttempt((n) => n + 1) };
}

/** Find like this: söker efter samma sorts ögonblick som klippet på url och öppnar chatten med sökningen.
 * busy är länken som söks just nu. */
export function useFindLike(profileId: string) {
  const router = useRouter();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function findLike(url: string) {
    setBusy(url);
    setError(null);
    try {
      const chat = await api.campaign.chats.create(profileId, "", url);
      router.push(hasCampaign(profileId) ? `/campaigns/${profileId}?tab=skapa&chatt=${chat.id}` : `/create?chatt=${chat.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "The search could not start.");
      setBusy(null);
    }
  }

  return { busy, error, findLike };
}

/** Formaten att välja bland. Tom lista tills de är hämtade, och felet när de inte gick att hämta. */
export function useFormats(id: string) {
  const [formats, setFormats] = useState<FormatChoice[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    api.campaign.profile
      .formats(id)
      .then((list) => alive && setFormats(list))
      .catch((err) => alive && setError(message(err)));
    return () => {
      alive = false;
    };
  }, [id]);

  return { formats, error };
}
