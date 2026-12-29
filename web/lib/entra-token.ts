import "server-only";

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

/** The browser-facing /api/auth/session body must never carry the API token. */
export function stripTokens(body: unknown): unknown {
  if (typeof body !== "object" || body === null) return body;
  const rest: Record<string, unknown> = { ...(body as Record<string, unknown>) };
  for (const k of ["accessToken", "expiresAt", "refreshToken"]) delete rest[k];
  return rest;
}
