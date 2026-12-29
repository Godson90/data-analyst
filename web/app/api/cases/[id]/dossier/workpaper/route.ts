import { ApiError, getWorkpaper } from "@/lib/api";

export const dynamic = "force-dynamic";

const HEADERS = { "Cache-Control": "no-store" };

/** Same-origin read of the case's workpaper (AI draft, current text, versions, diff); the token stays server-side. */
export async function GET(_request: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  try {
    return Response.json(await getWorkpaper(id), { headers: HEADERS });
  } catch (e) {
    const status = e instanceof ApiError && [401, 403, 404].includes(e.status) ? e.status : 502;
    return Response.json({ detail: "The workpaper could not be read." }, { status, headers: HEADERS });
  }
}
