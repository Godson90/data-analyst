import "server-only";
import NextAuth from "next-auth";
import MicrosoftEntraID from "next-auth/providers/microsoft-entra-id";
import { jwtCallback, sessionCallback, signInScope, type EntraToken } from "@/lib/entra-token";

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
    // The browser-visible session carries no tokens; the server reads them from the cookie.
    session: ({ session }) => sessionCallback(session),
  },
});
