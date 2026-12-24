import "server-only";

export function apiConfig(): { apiBase: string; token: string } | null {
  // TODO(phase-2): replace with Entra ID (MSAL) session
  const token = process.env.DEV_BEARER_TOKEN;
  const apiBase = process.env.API_BASE_URL;
  if (!token || !apiBase) return null;
  return { apiBase, token };
}
