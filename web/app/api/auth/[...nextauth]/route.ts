import { handlers } from "@/auth";

export const dynamic = "force-dynamic";

// The session callback exposes no tokens, so both GET and POST /api/auth/session are safe.
export const { GET, POST } = handlers;
