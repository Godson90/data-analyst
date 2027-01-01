import { NextResponse, type NextRequest } from "next/server";
import { buildCsp } from "@/lib/csp";
import { mergeSetCookies } from "@/lib/entra-token";

function securityHeaders(csp: string, dev: boolean): Record<string, string> {
  return {
    "Content-Security-Policy": csp,
    ...(dev ? {} : { "Strict-Transport-Security": "max-age=31536000; includeSubDomains" }),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cross-Origin-Opener-Policy": "same-origin",
  };
}

/**
 * Every app response carries a fresh-nonce Content Security Policy and the security headers; the
 * nonce reaches the render as the request's x-nonce (and its CSP, which Next reads to nonce its own
 * scripts). Outside dev it also runs Auth.js on every app request so a refreshed access token is
 * written back to the session cookie (server components cannot set cookies), and forwards the
 * refreshed cookie to the rest of this same request.
 */
export async function proxy(request: NextRequest) {
  const nonce = Buffer.from(crypto.getRandomValues(new Uint8Array(16))).toString("base64");
  const dev = process.env.NODE_ENV === "development";
  const csp = buildCsp(nonce, { dev });
  const headers = new Headers(request.headers);
  headers.set("x-nonce", nonce);
  headers.set("Content-Security-Policy", csp);

  let setCookies: string[] = [];
  if (process.env.APP_ENV !== "dev") {
    const { auth } = await import("@/auth");
    const res = await (auth as unknown as (r: Request) => Promise<Response>)(request);
    // A redirect or error from Auth.js is returned as it is, with the security headers added.
    if (res.status >= 300 && res.headers.has("location")) {
      for (const [k, v] of Object.entries(securityHeaders(csp, dev))) res.headers.set(k, v);
      return res;
    }
    setCookies = res.headers.getSetCookie();
    if (setCookies.length) headers.set("cookie", mergeSetCookies(request.headers.get("cookie") ?? "", setCookies));
  }
  const next = NextResponse.next({ request: { headers } });
  for (const [k, v] of Object.entries(securityHeaders(csp, dev))) next.headers.set(k, v);
  for (const c of setCookies) next.headers.append("set-cookie", c);
  return next;
}

export const config = {
  matcher: ["/((?!api/auth|_next/static|_next/image|favicon.ico|healthz).*)"],
};
