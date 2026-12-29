import "server-only";
import { getToken } from "next-auth/jwt";

/** Server-side Auth.js JWT contents; never serialised to the browser (see the auth route handler). */
export type EntraToken = {
  accessToken?: string;
  /** Epoch seconds. */
  expiresAt?: number;
  refreshToken?: string;
  error?: "RefreshFailed";
  [k: string]: unknown;
};

/** Refresh this long before the access token expires. */
const SKEW_SECONDS = 60;

const nowSeconds = () => Math.floor(Date.now() / 1000);

export function tokenEndpoint(issuer: string): string {
  return `${issuer.replace(/\/+$/, "").replace(/\/v2\.0$/, "")}/oauth2/v2.0/token`;
}

/** The scopes requested at sign-in: OIDC, offline access for the refresh token, and the API scope. */
export function signInScope(): string {
  const api = process.env.ENTRA_API_SCOPE;
  return ["openid", "profile", "email", "offline_access", ...(api ? [api] : [])].join(" ");
}

/** Exchanges the refresh token for a new access token; marks the token failed when it cannot. */
export async function refreshAccessToken(token: EntraToken): Promise<EntraToken> {
  const issuer = process.env.AUTH_MICROSOFT_ENTRA_ID_ISSUER;
  if (!token.refreshToken || !issuer) return { ...token, error: "RefreshFailed" };
  try {
    const res = await fetch(tokenEndpoint(issuer), {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({
        grant_type: "refresh_token",
        client_id: process.env.AUTH_MICROSOFT_ENTRA_ID_ID ?? "",
        client_secret: process.env.AUTH_MICROSOFT_ENTRA_ID_SECRET ?? "",
        refresh_token: token.refreshToken,
        scope: signInScope(),
      }),
      cache: "no-store",
    });
    if (!res.ok) return { ...token, error: "RefreshFailed" };
    const body = (await res.json()) as { access_token?: string; expires_in?: number; refresh_token?: string };
    if (!body.access_token) return { ...token, error: "RefreshFailed" };
    return {
      ...token,
      accessToken: body.access_token,
      expiresAt: nowSeconds() + (body.expires_in ?? 3600),
      refreshToken: body.refresh_token ?? token.refreshToken,
      error: undefined,
    };
  } catch {
    return { ...token, error: "RefreshFailed" };
  }
}

/** Auth.js `jwt` callback: store tokens at sign-in, refresh when (nearly) expired. */
export async function jwtCallback(
  token: EntraToken,
  account?: { access_token?: string; refresh_token?: string; expires_at?: number } | null,
): Promise<EntraToken> {
  if (account) {
    return {
      ...token,
      accessToken: account.access_token,
      refreshToken: account.refresh_token,
      expiresAt: account.expires_at ?? nowSeconds() + 3600,
      error: undefined,
    };
  }
  if (token.error) return token;
  if (token.expiresAt !== undefined && nowSeconds() < token.expiresAt - SKEW_SECONDS) return token;
  return refreshAccessToken(token);
}

/** Name of the Auth.js session cookie (Secure-prefixed outside dev, matching `useSecureCookies` in auth.ts). */
export function sessionCookieName(): string {
  return process.env.APP_ENV === "dev" ? "authjs.session-token" : "__Secure-authjs.session-token";
}

/**
 * Auth.js `session` callback. Its output is what /api/auth/session (GET and POST) sends to the
 * browser, so it exposes no token fields; the API token is read server-side with `readApiToken`.
 */
export function sessionCallback<S extends object>(session: S): S {
  const out: Record<string, unknown> = { ...(session as Record<string, unknown>) };
  for (const k of ["accessToken", "expiresAt", "refreshToken", "error"]) delete out[k];
  return out as S;
}

/**
 * Decodes the encrypted session cookie (server side only) and returns the API access token,
 * or null when there is no session, it failed to refresh, or the token has expired. Only the
 * Cookie header is consulted. Refreshing is done by the proxy, which persists the new cookie.
 */
export async function readApiToken(headers: Headers): Promise<string | null> {
  const cookie = headers.get("cookie");
  if (!cookie) return null;
  const token = (await getToken({
    req: { headers: new Headers({ cookie }) },
    secret: process.env.AUTH_SECRET,
    secureCookie: process.env.APP_ENV !== "dev",
    salt: sessionCookieName(),
    cookieName: sessionCookieName(),
  })) as EntraToken | null;
  if (!token?.accessToken || token.error) return null;
  if (token.expiresAt !== undefined && nowSeconds() >= token.expiresAt) return null;
  return token.accessToken;
}

/** Applies Set-Cookie headers to a request Cookie header (so the same request sees a refreshed session). */
export function mergeSetCookies(cookieHeader: string, setCookies: string[]): string {
  const jar = new Map<string, string>();
  for (const part of cookieHeader.split(/;\s*/)) {
    const eq = part.indexOf("=");
    if (eq > 0) jar.set(part.slice(0, eq), part.slice(eq + 1));
  }
  for (const sc of setCookies) {
    const [pair, ...attrs] = sc.split(/;\s*/);
    const eq = pair.indexOf("=");
    if (eq <= 0) continue;
    const name = pair.slice(0, eq);
    const value = pair.slice(eq + 1);
    const expired = attrs.some((a) => /^max-age=0$/i.test(a)) || value === "";
    if (expired) jar.delete(name);
    else jar.set(name, value);
  }
  return [...jar].map(([k, v]) => `${k}=${v}`).join("; ");
}
