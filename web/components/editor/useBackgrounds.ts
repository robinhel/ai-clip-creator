import { useCallback, useEffect, useState } from "react";
import { listBackgrounds } from "@/lib/api";
import type { BackgroundFile } from "@/lib/recipe";
import type { Backgrounds } from "./types";

/** Bakgrundsvideorna i läget split, på ett ställe: en uppladdad fil syns direkt både i väljaren och i förhandsvisningen. */
export function useBackgrounds(split: boolean): Backgrounds {
  const [files, setFiles] = useState<BackgroundFile[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!split) return;
    listBackgrounds()
      .then((list) => {
        setFiles(list);
        setError(null);
      })
      .catch((err: unknown) => setError(err instanceof Error ? err.message : "Could not load the background videos"));
  }, [split]);

  const add = useCallback((saved: BackgroundFile) => setFiles((prev) => [...(prev ?? []).filter((f) => f.file !== saved.file), saved]), []);
  return { files, error, add };
}
