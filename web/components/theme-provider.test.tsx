import { act, cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ThemeToggle } from "@/components/shell/theme-toggle";
import { ThemeProvider } from "./theme-provider";

/** jsdom has no matchMedia; report the given OS preference for prefers-color-scheme: dark. */
function prefer(scheme: "light" | "dark") {
  vi.stubGlobal(
    "matchMedia",
    vi.fn((query: string) => ({
      matches: query.includes("dark") ? scheme === "dark" : false,
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  );
}

afterEach(() => {
  cleanup();
  localStorage.clear();
  document.documentElement.className = "";
  vi.unstubAllGlobals();
});

const app = (
  <ThemeProvider>
    <ThemeToggle />
  </ThemeProvider>
);

describe("theme preference", () => {
  it("follows a light operating-system preference when nothing is stored", async () => {
    prefer("light");
    await act(async () => render(app));
    expect(document.documentElement.classList.contains("dark")).toBe(false);
  });

  it("follows a dark operating-system preference when nothing is stored", async () => {
    prefer("dark");
    await act(async () => render(app));
    expect(document.documentElement.classList.contains("dark")).toBe(true);
  });

  it("remembers an explicit choice that differs from the system", async () => {
    prefer("light");
    await act(async () => render(app));
    await userEvent.click(screen.getByRole("button", { name: "Toggle theme" }));
    expect(localStorage.getItem("theme")).toBe("dark");
    expect(document.documentElement.classList.contains("dark")).toBe(true);
  });

  it("goes back to following the system when the user switches to the system's theme", async () => {
    prefer("light");
    localStorage.setItem("theme", "dark");
    await act(async () => render(app));
    await userEvent.click(screen.getByRole("button", { name: "Toggle theme" }));
    expect(localStorage.getItem("theme")).toBe("system");
    expect(document.documentElement.classList.contains("dark")).toBe(false);
  });
});
