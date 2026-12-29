import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

let cookieValue: string | undefined;
vi.mock("next/headers", () => ({
  cookies: async () => ({
    get: (name: string) =>
      name === "dev_user" && cookieValue !== undefined ? { name, value: cookieValue } : undefined,
  }),
}));

const authMock = vi.hoisted(() => ({ auth: vi.fn() }));
vi.mock("@/auth", () => authMock);

import { getSession } from "./session";

const TOKENS = JSON.stringify({ "auditor-1": "tok-a1", "auditor-2": "tok-a2", "supervisor-1": "tok-s1" });

beforeEach(() => {
  authMock.auth.mockReset();
  cookieValue = undefined;
  vi.stubEnv("API_BASE_URL", "http://api");
});
afterEach(() => vi.unstubAllEnvs());

describe("getSession", () => {
  it("in dev, the cookie selects that user's token", async () => {
    vi.stubEnv("APP_ENV", "dev");
    vi.stubEnv("DEV_TOKENS", TOKENS);
    cookieValue = "auditor-2";
    expect(await getSession()).toEqual({ apiBase: "http://api", token: "tok-a2", devUser: "auditor-2" });
  });
  it("in dev, an unknown cookie falls back to the first user", async () => {
    vi.stubEnv("APP_ENV", "dev");
    vi.stubEnv("DEV_TOKENS", TOKENS);
    cookieValue = "nobody";
    expect(await getSession()).toEqual({ apiBase: "http://api", token: "tok-a1", devUser: "auditor-1" });
  });
  it("in dev with no cookie, uses the first user", async () => {
    vi.stubEnv("APP_ENV", "dev");
    vi.stubEnv("DEV_TOKENS", TOKENS);
    expect((await getSession())?.token).toBe("tok-a1");
  });
  it("outside dev, ignores the cookie, DEV_TOKENS and DEV_BEARER_TOKEN", async () => {
    vi.stubEnv("APP_ENV", "production");
    vi.stubEnv("DEV_TOKENS", TOKENS);
    vi.stubEnv("DEV_BEARER_TOKEN", "bearer");
    cookieValue = "auditor-2";
    authMock.auth.mockResolvedValue(null);
    expect(await getSession()).toBeNull();
  });
  it("outside dev with no Auth.js session is null", async () => {
    vi.stubEnv("APP_ENV", "production");
    authMock.auth.mockResolvedValue(null);
    expect(await getSession()).toBeNull();
  });
  it("outside dev, returns the Auth.js session's access token", async () => {
    vi.stubEnv("APP_ENV", "production");
    vi.stubEnv("DEV_BEARER_TOKEN", "bearer");
    authMock.auth.mockResolvedValue({ accessToken: "entra-tok", expiresAt: 9e9 });
    expect(await getSession()).toEqual({ apiBase: "http://api", token: "entra-tok", devUser: null });
  });
  it("outside dev, a session whose refresh failed is null", async () => {
    vi.stubEnv("APP_ENV", "production");
    authMock.auth.mockResolvedValue({ accessToken: "old", error: "RefreshFailed" });
    expect(await getSession()).toBeNull();
  });
  it("in dev, never consults Auth.js and still honours DEV_BEARER_TOKEN", async () => {
    vi.stubEnv("APP_ENV", "dev");
    vi.stubEnv("DEV_BEARER_TOKEN", "bearer");
    expect(await getSession()).toEqual({ apiBase: "http://api", token: "bearer", devUser: null });
    expect(authMock.auth).not.toHaveBeenCalled();
  });
  it("is null without an API base", async () => {
    vi.stubEnv("APP_ENV", "dev");
    vi.stubEnv("API_BASE_URL", "");
    vi.stubEnv("DEV_BEARER_TOKEN", "bearer");
    expect(await getSession()).toBeNull();
  });
  it("is null in dev when DEV_TOKENS is malformed and no bearer is set", async () => {
    vi.stubEnv("APP_ENV", "dev");
    vi.stubEnv("DEV_TOKENS", "{not json");
    vi.stubEnv("DEV_BEARER_TOKEN", "");
    expect(await getSession()).toBeNull();
  });
});
