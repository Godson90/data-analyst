"use client";

import { MoonIcon, SunIcon } from "lucide-react";
import { useTheme } from "next-themes";
import { Button } from "@/components/ui/button";

export function ThemeToggle() {
  const { resolvedTheme, setTheme } = useTheme();
  const next = resolvedTheme === "light" ? "dark" : "light";
  // The label must not depend on the theme: the server renders before the stored theme is known,
  // so a "Switch to X theme" label mismatched at hydration whenever the stored theme was light.
  return (
    <Button variant="ghost" size="icon" aria-label="Toggle theme" onClick={() => setTheme(next)}>
      <SunIcon className="hidden size-4 dark:block" aria-hidden />
      <MoonIcon className="size-4 dark:hidden" aria-hidden />
    </Button>
  );
}
