import { afterEach, describe, expect, it, vi } from "vitest";

const authMock = vi.hoisted(() => ({ auth: vi.fn() }));
vi.mock("@/auth", () => authMock);

import { NextRequest } from "next/server";
import { proxy } from "./proxy";

afterEach(() => {
  vi.unstubAllEnvs();
  authMock.auth.mockReset();
});

const req = () => new NextRequest("http://x/cases", { headers: { cookie: "s=old; a=1" } });

describe("proxy", () => {
  it("persists a refreshed session cookie and forwards it to the same request", async () => {
    vi.stubEnv("APP_ENV", "production");
    const refreshed = new Response(null);
    refreshed.headers.append("set-cookie", "s=new; Path=/; HttpOnly");
    authMock.auth.mockResolvedValue(refreshed);
    const res = await proxy(req());
    expect(res.headers.getSetCookie()).toEqual(["s=new; Path=/; HttpOnly"]);
    // NextResponse.next({request}) exposes forwarded request headers via x-middleware-request-*
    expect(res.headers.get("x-middleware-request-cookie")).toBe("s=new; a=1");
  });
  it("does nothing in dev and never loads Auth.js", async () => {
    vi.stubEnv("APP_ENV", "dev");
    await proxy(req());
    expect(authMock.auth).not.toHaveBeenCalled();
  });
  it("sets CSP with a fresh nonce on each request and x-nonce on the forwarded request", async () => {
    vi.stubEnv("APP_ENV", "dev");
    const nonceOf = (res: Response) => {
      const csp = res.headers.get("content-security-policy")!;
      const nonce = /'nonce-([^']+)'/.exec(csp)![1];
      expect(res.headers.get("x-middleware-request-x-nonce")).toBe(nonce);
      expect(res.headers.get("x-middleware-request-content-security-policy")).toBe(csp);
      expect(Buffer.from(nonce, "base64")).toHaveLength(16);
      return nonce;
    };
    const a = nonceOf(await proxy(req()));
    const b = nonceOf(await proxy(req()));
    expect(a).not.toBe(b);
  });
  it("sets the nonce CSP and security headers on the production path too", async () => {
    vi.stubEnv("APP_ENV", "production");
    authMock.auth.mockResolvedValue(new Response(null));
    const res = await proxy(req());
    expect(res.headers.get("content-security-policy")).toMatch(/'nonce-[^']+'/);
    expect(res.headers.get("x-middleware-request-x-nonce")).toBeTruthy();
    expect(res.headers.get("x-content-type-options")).toBe("nosniff");
    expect(res.headers.get("referrer-policy")).toBe("no-referrer");
    expect(res.headers.get("permissions-policy")).toBe("camera=(), microphone=(), geolocation=()");
    expect(res.headers.get("cross-origin-opener-policy")).toBe("same-origin");
  });
  it("sends HSTS only outside dev", async () => {
    vi.stubEnv("NODE_ENV", "development");
    vi.stubEnv("APP_ENV", "dev");
    const dev = await proxy(req());
    expect(dev.headers.get("strict-transport-security")).toBeNull();
    expect(dev.headers.get("content-security-policy")).toContain("'unsafe-eval'");
    vi.stubEnv("NODE_ENV", "production");
    const prod = await proxy(req());
    expect(prod.headers.get("strict-transport-security")).toBe("max-age=31536000; includeSubDomains");
    expect(prod.headers.get("content-security-policy")).not.toContain("'unsafe-eval'");
  });
  it("keeps the refreshed cookie and forwards x-nonce when the session is refreshed", async () => {
    vi.stubEnv("APP_ENV", "production");
    const refreshed = new Response(null);
    refreshed.headers.append("set-cookie", "s=new; Path=/");
    authMock.auth.mockResolvedValue(refreshed);
    const res = await proxy(req());
    expect(res.headers.get("x-middleware-request-x-nonce")).toBeTruthy();
    expect(res.headers.get("content-security-policy")).toBeTruthy();
  });
});
