import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

const session = vi.hoisted(() => ({
  getSession: vi.fn(),
  devTokens: vi.fn(() => null),
}));
const redirect = vi.hoisted(() =>
  vi.fn((to: string) => {
    throw new Error(`REDIRECT:${to}`);
  }),
);
vi.mock("@/lib/session", () => ({ ...session, SIGN_IN_PATH: "/api/auth/signin?callbackUrl=%2F" }));
vi.mock("next/server", () => ({ connection: async () => {} }));
vi.mock("next/navigation", () => ({ redirect, usePathname: () => "/", useRouter: () => ({ push: () => {}, refresh: () => {} }) }));
vi.mock("@/app/actions", () => ({ switchDevUser: async () => {} }));
vi.mock("next-themes", () => ({ useTheme: () => ({ resolvedTheme: "dark", setTheme: () => {} }) }));

const api = vi.hoisted(() => ({
  getMe: vi.fn(),
  listCases: vi.fn(),
  listUsers: vi.fn(),
}));
vi.mock("@/lib/api", async () => {
  const { ApiError } = await vi.importActual<typeof import("@/lib/api")>("@/lib/api");
  return { ...api, ApiError };
});

import { ApiError } from "@/lib/api";
import AppLayout from "./layout";

beforeAll(() => {
  window.matchMedia ??= ((q: string) => ({
    matches: false,
    media: q,
    addEventListener: () => {},
    removeEventListener: () => {},
  })) as unknown as typeof window.matchMedia;
});
beforeEach(() => vi.stubEnv("APP_ENV", "dev"));
afterEach(() => {
  vi.unstubAllEnvs();
  cleanup();
  vi.clearAllMocks();
});

const signedIn = () => session.getSession.mockResolvedValue({ apiBase: "http://api", token: "t", devUser: null });
const child = <p>page body</p>;

describe("(app) layout", () => {
  it("shows the configuration notice when no session is configured", async () => {
    session.getSession.mockResolvedValue(null);
    render(await AppLayout({ children: child }));
    expect(screen.getByText("No credentials are configured for this session.")).toBeTruthy();
    expect(screen.queryByText("page body")).toBeNull();
  });

  it("shows the session-expired notice on a 401 from /me, without rendering the page", async () => {
    signedIn();
    api.getMe.mockRejectedValue(new ApiError(401));
    render(await AppLayout({ children: child }));
    expect(screen.getByText("Your session has expired; reload to sign in again.")).toBeTruthy();
    expect(screen.queryByText("page body")).toBeNull();
  });

  it("shows an unavailable notice on other API failures", async () => {
    signedIn();
    api.getMe.mockRejectedValue(new ApiError(503));
    render(await AppLayout({ children: child }));
    expect(screen.getByText("The case service could not be reached. Try again shortly.")).toBeTruthy();
  });

  it("renders the shell for an auditor: no All cases or Audit log, with queue count and footer", async () => {
    signedIn();
    api.getMe.mockResolvedValue({ user_id: "auditor-1", display_name: "Dana R.", roles: ["auditor"] });
    api.listCases.mockResolvedValue([
      { state: "open", assignees: ["auditor-1"] },
      { state: "needs_follow_up", assignees: ["auditor-1"] },
      { state: "confirmed", assignees: ["auditor-1"] },
    ]);
    render(await AppLayout({ children: child }));
    expect(screen.getByText("page body")).toBeTruthy();
    for (const label of ["Dashboard", "My queue", "Analytics", "Vendors"]) {
      expect(screen.getAllByText(label).length).toBeGreaterThan(0);
    }
    expect(screen.queryByText("All cases")).toBeNull();
    expect(screen.queryByText("Referrals")).toBeNull();
    expect(screen.queryByText("Audit log")).toBeNull();
    expect(screen.getByText("2")).toBeTruthy();
    expect(screen.getByText(/Dana R\. · Auditor/)).toBeTruthy();
    expect(screen.queryByText("DEV")).toBeNull();
  });

  it("hides My queue from oversight and shows All cases and Audit log", async () => {
    signedIn();
    api.getMe.mockResolvedValue({ user_id: "o-1", display_name: "Omar O.", roles: ["oversight"] });
    api.listCases.mockResolvedValue([]);
    render(await AppLayout({ children: child }));
    expect(screen.queryByText("My queue")).toBeNull();
    expect(screen.getAllByText("All cases").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Audit log").length).toBeGreaterThan(0);
  });

  it("outside dev, redirects to sign-in when there is no Auth.js session", async () => {
    vi.stubEnv("APP_ENV", "production");
    vi.stubEnv("API_BASE_URL", "http://api");
    session.getSession.mockResolvedValue(null);
    await expect(AppLayout({ children: child })).rejects.toThrow("REDIRECT:/api/auth/signin?callbackUrl=%2F");
  });

  it("outside dev, redirects to sign-in on a 401 from the API (e.g. insufficient_claims), without retrying", async () => {
    vi.stubEnv("APP_ENV", "production");
    signedIn();
    api.getMe.mockRejectedValue(new ApiError(401, undefined, true));
    await expect(AppLayout({ children: child })).rejects.toThrow("REDIRECT:/api/auth/signin?callbackUrl=%2F");
    expect(api.getMe).toHaveBeenCalledTimes(1);
  });
});
