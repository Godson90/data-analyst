import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { jwtCallback, refreshAccessToken, stripTokens, tokenEndpoint } from "./entra-token";

beforeEach(() => {
  vi.stubEnv("AUTH_MICROSOFT_ENTRA_ID_ISSUER", "https://login.microsoftonline.com/T/v2.0/");
  vi.stubEnv("AUTH_MICROSOFT_ENTRA_ID_ID", "cid");
  vi.stubEnv("AUTH_MICROSOFT_ENTRA_ID_SECRET", "sec");
  vi.stubEnv("ENTRA_API_SCOPE", "api://x/Cases.ReadWrite");
});
afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

const now = () => Math.floor(Date.now() / 1000);

describe("entra tokens", () => {
  it("derives the v2.0 token endpoint from the issuer", () => {
    expect(tokenEndpoint("https://login.microsoftonline.com/T/v2.0/")).toBe(
      "https://login.microsoftonline.com/T/oauth2/v2.0/token",
    );
  });
  it("stores tokens at sign-in", async () => {
    const t = await jwtCallback({}, { access_token: "a", refresh_token: "r", expires_at: 123 });
    expect(t).toMatchObject({ accessToken: "a", refreshToken: "r", expiresAt: 123 });
  });
  it("keeps a still-valid token without calling Entra", async () => {
    const f = vi.fn();
    vi.stubGlobal("fetch", f);
    const tok = { accessToken: "a", refreshToken: "r", expiresAt: now() + 3000 };
    expect(await jwtCallback(tok)).toBe(tok);
    expect(f).not.toHaveBeenCalled();
  });
  it("refreshes an expired token with the refresh token", async () => {
    const f = vi.fn(async () => Response.json({ access_token: "new", expires_in: 3600, refresh_token: "r2" }));
    vi.stubGlobal("fetch", f);
    const t = await jwtCallback({ accessToken: "a", refreshToken: "r", expiresAt: now() - 5 });
    expect(t).toMatchObject({ accessToken: "new", refreshToken: "r2" });
    const [url, init] = f.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("https://login.microsoftonline.com/T/oauth2/v2.0/token");
    expect((init.body as URLSearchParams).get("grant_type")).toBe("refresh_token");
  });
  it("marks the session failed when the refresh is rejected or throws", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("{}", { status: 400 })));
    expect((await refreshAccessToken({ refreshToken: "r" })).error).toBe("RefreshFailed");
    vi.stubGlobal("fetch", vi.fn(async () => { throw new Error("net"); }));
    expect((await refreshAccessToken({ refreshToken: "r" })).error).toBe("RefreshFailed");
    expect((await refreshAccessToken({})).error).toBe("RefreshFailed");
  });
  it("strips tokens from the browser-facing session body", () => {
    expect(stripTokens({ user: { name: "n" }, accessToken: "a", expiresAt: 1, refreshToken: "r" })).toEqual({ user: { name: "n" } });
  });
});
