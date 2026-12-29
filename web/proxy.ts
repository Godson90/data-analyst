import { NextResponse, type NextRequest } from "next/server";
import { mergeSetCookies } from "@/lib/entra-token";

/**
 * Outside dev, runs Auth.js on every app request so a refreshed access token is written back to
 * the session cookie (server components cannot set cookies), and forwards the refreshed cookie to
 * the rest of this same request.
 */
export async function proxy(request: NextRequest) {
  if (process.env.APP_ENV === "dev") return NextResponse.next();
  const { auth } = await import("@/auth");
  const res = await (auth as unknown as (r: Request) => Promise<Response>)(request);
  const setCookies = res.headers.getSetCookie();
  if (!setCookies.length) return res;
  const headers = new Headers(request.headers);
  headers.set("cookie", mergeSetCookies(request.headers.get("cookie") ?? "", setCookies));
  const next = NextResponse.next({ request: { headers } });
  for (const c of setCookies) next.headers.append("set-cookie", c);
  return next;
}

export const config = { matcher: ["/((?!api/auth|_next/static|_next/image|favicon.ico).*)"] };
