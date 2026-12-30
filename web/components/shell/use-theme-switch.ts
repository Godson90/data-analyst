"use client";

import { useTheme } from "next-themes";

/**
 * The theme to switch to and the switch itself. With no stored choice the app follows the
 * operating system's light/dark preference. A switch back to the system's own theme stores
 * "system", so the app keeps following the system afterwards instead of pinning that theme.
 */
export function useThemeSwitch() {
  const { resolvedTheme, systemTheme, setTheme } = useTheme();
  const next = resolvedTheme === "light" ? "dark" : "light";
  const toggle = () => setTheme(next === systemTheme ? "system" : next);
  return { next, toggle } as const;
}
