"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { DEFAULT_VIEW, SavedViews, type QueueFilter, type SavedView } from "@/lib/queue";

export function SavedViewsMenu({
  filter,
  onApply,
}: {
  filter: QueueFilter;
  onApply: (f: QueueFilter) => void;
}) {
  const [views, setViews] = useState<SavedView[]>([DEFAULT_VIEW]);
  const [selected, setSelected] = useState("");
  const [naming, setNaming] = useState(false);
  const [name, setName] = useState("");


  const current = views.find((v) => v.name === selected);

  function save() {
    SavedViews.save(name, filter);
    setViews(SavedViews.load());
    setSelected(name.trim());
    setName("");
    setNaming(false);
  }

  return (
    <div className="flex flex-wrap items-center gap-2">
      <label className="flex items-center gap-1 text-xs text-muted-foreground">
        Saved views
        <select
          className="h-7 rounded-lg border border-input bg-background px-2 text-sm text-foreground"
          value={selected}
          // localStorage is read when the menu is used, never during render.
          onFocus={() => setViews(SavedViews.load())}
          onChange={(e) => {
            setSelected(e.target.value);
            const v = views.find((x) => x.name === e.target.value);
            if (v) onApply(v.filter);
          }}
        >
          <option value="">Choose a view…</option>
          {views.map((v) => (
            <option key={v.name} value={v.name}>
              {v.name}
            </option>
          ))}
        </select>
      </label>
      {current && !current.builtIn && (
        <Button
          variant="ghost"
          size="xs"
          onClick={() => {
            SavedViews.remove(current.name);
            setViews(SavedViews.load());
            setSelected("");
          }}
        >
          Delete view
        </Button>
      )}
      {naming ? (
        <form
          className="flex items-center gap-1"
          onSubmit={(e) => {
            e.preventDefault();
            save();
          }}
        >
          <Input
            autoFocus
            aria-label="View name"
            placeholder="View name"
            className="h-7 w-40 text-sm"
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
          <Button type="submit" size="xs" disabled={!name.trim()}>
            Save
          </Button>
          <Button type="button" variant="ghost" size="xs" onClick={() => setNaming(false)}>
            Cancel
          </Button>
        </form>
      ) : (
        <Button variant="outline" size="xs" onClick={() => setNaming(true)}>
          Save current filters
        </Button>
      )}
    </div>
  );
}
