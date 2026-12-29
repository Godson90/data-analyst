import "server-only";
import { cookies } from "next/headers";

export type Session = { apiBase: string; token: string; devUser: string | null };

export const DEV_USER_COOKIE = "dev_user";

/** Parsed DEV_TOKENS (user id -> token) when running in dev, else null. */
export function devTokens(): Record<string, string> | null {
  if (process.env.APP_ENV !== "dev" || !process.env.DEV_TOKENS) return null;
  try {
    const parsed: unknown = JSON.parse(process.env.DEV_TOKENS);
    if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) return null;
    const out: Record<string, string> = {};
    for (const [k, v] of Object.entries(parsed)) if (typeof v === "string" && v) out[k] = v;
    return Object.keys(out).length ? out : null;
  } catch {
    return null;
  }
}

/** Where an unauthenticated non-dev user goes to sign in (Auth.js's sign-in page). */
export const SIGN_IN_PATH = "/api/auth/signin?callbackUrl=%2F";

export async function getSession(): Promise<Session | null> {
  const apiBase = process.env.API_BASE_URL;
  if (!apiBase) return null;

  // DEV_TOKENS / DEV_BEARER_TOKEN and the dev cookie are honoured only when APP_ENV=dev.
  if (process.env.APP_ENV !== "dev") {
    const { auth } = await import("@/auth");
    const s = await auth();
    if (!s?.accessToken || s.error) return null;
    return { apiBase, token: s.accessToken, devUser: null };
  }

  const tokens = devTokens();
  if (tokens) {
    const wanted = (await cookies()).get(DEV_USER_COOKIE)?.value;
    const devUser = wanted !== undefined && Object.hasOwn(tokens, wanted) ? wanted : Object.keys(tokens)[0];
    return { apiBase, token: tokens[devUser], devUser };
  }

  const token = process.env.DEV_BEARER_TOKEN;
  if (!token) return null;
  return { apiBase, token, devUser: null };
}
