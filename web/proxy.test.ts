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
});
