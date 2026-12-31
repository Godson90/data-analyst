"use client";

import { ThemeProvider as NextThemesProvider } from "next-themes";

// next-themes renders its "set the theme before first paint" <script> inside this client component.
// The server-rendered copy runs as the page loads; on the client React 19 warns about any executable
// <script> it renders. Marking the client copy non-executable silences that warning without changing
// behaviour: the theme is already applied by the time React hydrates.
const scriptProps = typeof window === "undefined" ? undefined : ({ type: "application/json" } as const);

export function ThemeProvider({ children, nonce }: { children: React.ReactNode; nonce?: string }) {
  return (
    // No stored choice: follow the operating system's light/dark preference (prefers-color-scheme).
    <NextThemesProvider
      attribute="class"
      defaultTheme="system"
      enableSystem
      disableTransitionOnChange
      nonce={nonce}
      scriptProps={scriptProps}
    >
      {children}
    </NextThemesProvider>
  );
}
