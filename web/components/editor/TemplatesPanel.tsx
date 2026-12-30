"use client";

import { useEffect, useState } from "react";
import { Loader2, Save, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { deleteTemplate, listTemplates, saveTemplate } from "@/lib/api";
import { captionTrack, type EditTemplate, type Recipe } from "@/lib/recipe";
import { CheckField, TextField } from "./fields";
import { withCaptions } from "./CaptionsPanel";
import { layoutToSave } from "./effects";
import { templateLayout, withLayout, type LayoutContext } from "./layoutChange";
import type { Apply } from "./types";

/** Mallen på klippet, som ett steg i historiken. */
function withTemplate(recipe: Recipe, part: EditTemplate["part"], context: LayoutContext): Recipe {
  const next = part.layout ? withLayout(recipe, templateLayout(recipe, part.layout), context) : recipe;
  return part.captions ? withCaptions(next, (t) => ({ ...t, ...part.captions })) : next;
}

/** Spara undertextens stil och layouten som en mall, använd en mall på klippet, ta bort en mall. */
export function TemplatesPanel({ recipe, apply, context }: { recipe: Recipe; apply: Apply; context: LayoutContext }) {
  const [list, setList] = useState<EditTemplate[] | null>(null);
  const [name, setName] = useState("");
  const [parts, setParts] = useState({ captions: true, layout: true });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    listTemplates()
      .then(setList)
      .catch((err) => setError(err instanceof Error ? err.message : "Could not load the templates"));
  }, []);

  async function run(fn: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await fn();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Something went wrong");
    } finally {
      setBusy(false);
    }
  }

  function save() {
    const cap = captionTrack(recipe);
    const part: EditTemplate["part"] = {};
    if (parts.captions && cap) {
      const { preset, words_per_page, max_lines, animation, position, style } = cap;
      part.captions = { preset, words_per_page, max_lines, animation, position, style };
    }
    if (parts.layout) part.layout = layoutToSave(recipe.layout);
    void run(async () => {
      const saved = await saveTemplate(name.trim(), part);
      setList((prev) => [...(prev ?? []).filter((t) => t.id !== saved.id), saved]);
      setName("");
    });
  }

  return (
    <div className="space-y-4">
      <section className="space-y-2">
        <h3 className="text-sm font-medium">Save as template</h3>
        <TextField label="Name" value={name} maxLength={60} onChange={setName} placeholder="For example Yellow, camera on top" />
        <div className="flex gap-4">
          <CheckField label="Caption style" checked={parts.captions} onChange={(captions) => setParts({ ...parts, captions })} />
          <CheckField label="Layout" checked={parts.layout} onChange={(layout) => setParts({ ...parts, layout })} />
        </div>
        <Button size="sm" onClick={save} disabled={busy || !name.trim() || (!parts.captions && !parts.layout)}>
          {busy ? <Loader2 className="animate-spin" aria-hidden /> : <Save aria-hidden />}
          Save template
        </Button>
      </section>
      {error && (
        <p role="alert" className="text-sm text-[#fca5a5]">
          {error}
        </p>
      )}
      <section className="space-y-2">
        <h3 className="text-sm font-medium">Templates</h3>
        {list === null && !error && <p className="text-xs text-muted-foreground">Loading...</p>}
        {list?.length === 0 && <p className="text-xs text-muted-foreground">No templates yet.</p>}
        {list?.map((t) => (
          <div key={t.id} className="flex items-center justify-between gap-2 rounded-lg border border-line px-2 py-1.5 text-sm">
            <span className="truncate">
              {t.name}
              <span className="ml-1 text-xs text-muted-foreground">{[t.part.captions && "captions", t.part.layout && "layout"].filter(Boolean).join(" + ")}</span>
            </span>
            <span className="flex shrink-0 gap-1">
              <Button variant="outline" size="sm" onClick={() => apply(withTemplate(recipe, t.part, context))}>
                Use
              </Button>
              <Button
                variant="ghost"
                size="icon-sm"
                aria-label={`Delete the template ${t.name}`}
                disabled={busy}
                onClick={() =>
                  void run(async () => {
                    await deleteTemplate(t.id);
                    setList((prev) => prev?.filter((x) => x.id !== t.id) ?? null);
                  })
                }
              >
                <Trash2 aria-hidden />
              </Button>
            </span>
          </div>
        ))}
      </section>
    </div>
  );
}
