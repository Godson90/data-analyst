"use client";

import { useEffect, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { SearchIcon } from "lucide-react";
import {
  Command,
  CommandDialog,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from "@/components/ui/command";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { isTyping } from "@/lib/use-list-keys";

export type SearchResult = { type: "case" | "vendor" | "page"; label: string; href: string };

const GROUPS: { type: SearchResult["type"]; heading: string }[] = [
  { type: "case", heading: "Cases" },
  { type: "vendor", heading: "Vendors" },
  { type: "page", heading: "Pages" },
];

const SHORTCUTS: [string, string][] = [
  ["⌘K / Ctrl+K", "Open search"],
  ["/", "Open search"],
  ["J / K", "Move through a list"],
  ["Enter", "Open the highlighted row"],
  ["?", "Show this help"],
];

/**
 * Header search trigger plus the ⌘K palette. Results come from our own /api/search
 * route (the API token never reaches the browser). ⌘K works even inside inputs;
 * "/" and "?" never fire while typing.
 */
export function CommandPalette() {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  const [help, setHelp] = useState(false);
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<SearchResult[]>([]);
  const [failed, setFailed] = useState(false);
  const latest = useRef(0);

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      const pressed = event["key"];
      if ((event.metaKey || event.ctrlKey) && pressed.toLowerCase() === "k") {
        event.preventDefault();
        setOpen((o) => !o);
        return;
      }
      if (event.metaKey || event.ctrlKey || event.altKey || isTyping(event.target)) return;
      if (pressed === "/") {
        event.preventDefault();
        setOpen(true);
      } else if (pressed === "?") {
        event.preventDefault();
        setHelp(true);
      }
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  useEffect(() => {
    if (!open) return;
    const id = ++latest.current;
    const timer = setTimeout(async () => {
      try {
        const res = await fetch(`/api/search?q=${encodeURIComponent(query.trim())}`, { cache: "no-store" });
        if (!res.ok) throw new Error(String(res.status));
        const body = (await res.json()) as { results: SearchResult[] };
        if (id !== latest.current) return;
        setResults(body.results);
        setFailed(false);
      } catch {
        if (id === latest.current) {
          setResults([]);
          setFailed(true);
        }
      }
    }, 150);
    return () => clearTimeout(timer);
  }, [query, open]);

  function onOpenChange(next: boolean) {
    setOpen(next);
    if (!next) {
      setQuery("");
      setResults([]);
    }
  }

  function go(href: string) {
    onOpenChange(false);
    router.push(href);
  }

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        aria-label="Search cases, vendors and pages"
        className="flex size-11 items-center justify-center gap-2 rounded-md border border-border text-xs text-muted-foreground hover:text-foreground sm:h-8 sm:w-auto sm:px-3"
      >
        <SearchIcon className="size-3.5" aria-hidden />
        <kbd className="hidden font-sans sm:inline">⌘K</kbd>
        <span className="hidden sm:inline">Search cases, vendors…</span>
      </button>
      <CommandDialog open={open} onOpenChange={onOpenChange} title="Search" description="Search cases, vendors and pages">
        {/* The server filters; cmdk only handles selection and arrow keys. */}
        <Command shouldFilter={false}>
        <CommandInput value={query} onValueChange={setQuery} placeholder="Search cases, vendors, rules…" />
        <CommandList>
          <CommandEmpty>{failed ? "Search is unavailable. Try again shortly." : "No matches."}</CommandEmpty>
          {GROUPS.map(({ type, heading }) => {
            const items = results.filter((r) => r.type === type);
            return items.length === 0 ? null : (
              <CommandGroup key={type} heading={heading}>
                {items.map((r) => (
                  <CommandItem key={r.href} value={r.href} onSelect={() => go(r.href)}>
                    <span className="truncate">{r.label}</span>
                  </CommandItem>
                ))}
              </CommandGroup>
            );
          })}
        </CommandList>
        </Command>
      </CommandDialog>
      <Dialog open={help} onOpenChange={setHelp}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Keyboard shortcuts</DialogTitle>
            <DialogDescription>Shortcuts are off while you type in a field.</DialogDescription>
          </DialogHeader>
          <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-sm">
            {SHORTCUTS.map(([keys, what]) => (
              <div key={keys} className="contents">
                <dt><kbd className="font-sans text-muted-foreground">{keys}</kbd></dt>
                <dd>{what}</dd>
              </div>
            ))}
          </dl>
        </DialogContent>
      </Dialog>
    </>
  );
}
