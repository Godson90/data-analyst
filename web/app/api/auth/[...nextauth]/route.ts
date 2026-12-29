import { handlers } from "@/auth";
import { stripTokens } from "@/lib/entra-token";

export const dynamic = "force-dynamic";

export async function GET(request: Request) {
  const res = await handlers.GET(request as never);
  if (!new URL(request.url).pathname.endsWith("/api/auth/session")) return res;
  const body = stripTokens(await res.clone().json().catch(() => null));
  const headers = new Headers(res.headers);
  headers.delete("content-length");
  return new Response(JSON.stringify(body), { status: res.status, headers });
}

export const POST = (request: Request) => handlers.POST(request as never);
