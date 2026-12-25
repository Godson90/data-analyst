import { renderToString } from "react-dom/server";
import { render, screen } from "@testing-library/react";
import { ThemeProvider } from "next-themes";
import { afterEach, expect, it } from "vitest";
import { ThemeToggle } from "./theme-toggle";

const withProvider = (
  <ThemeProvider attribute="class" defaultTheme="dark" enableSystem={false}>
    <ThemeToggle />
  </ThemeProvider>
);

afterEach(() => localStorage.clear());

it("labels the button the same on the server and when the stored theme is light (no hydration mismatch)", () => {
  const server = /aria-label="([^"]*)"/.exec(renderToString(withProvider))?.[1];
  localStorage.setItem("theme", "light");
  render(withProvider);
  expect(screen.getByRole("button").getAttribute("aria-label")).toBe(server);
});
