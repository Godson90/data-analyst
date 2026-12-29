import "server-only";
import NextAuth from "next-auth";
import MicrosoftEntraID from "next-auth/providers/microsoft-entra-id";
import { jwtCallback, signInScope, type EntraToken } from "@/lib/entra-token";

declare module "next-auth" {
  interface Session {
    /** API access token. Server-side only: stripped from /api/auth/session. */
    accessToken?: string;
    expiresAt?: number;
    error?: "RefreshFailed";
  }
}

/**
 * OIDC authorization code + PKCE against Entra ID. The session is a JWT held in an encrypted,
 * HttpOnly, SameSite=Lax cookie (Secure outside dev); the API token lives only inside it.
 * Reads AUTH_SECRET, AUTH_MICROSOFT_ENTRA_ID_ID/_SECRET/_ISSUER, ENTRA_API_SCOPE.
 */
export const { handlers, auth } = NextAuth({
  providers: [
    MicrosoftEntraID({
      clientId: process.env.AUTH_MICROSOFT_ENTRA_ID_ID,
      clientSecret: process.env.AUTH_MICROSOFT_ENTRA_ID_SECRET,
      issuer: process.env.AUTH_MICROSOFT_ENTRA_ID_ISSUER,
      authorization: { params: { scope: signInScope() } },
    }),
  ],
  session: { strategy: "jwt", maxAge: 8 * 60 * 60 },
  useSecureCookies: process.env.APP_ENV !== "dev",
  callbacks: {
    jwt: ({ token, account }) => jwtCallback(token as EntraToken, account) as Promise<typeof token>,
    session: ({ session, token }) => {
      const t = token as EntraToken;
      session.accessToken = t.accessToken;
      session.expiresAt = t.expiresAt;
      session.error = t.error;
      return session;
    },
  },
});
