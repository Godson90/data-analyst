import { ApiError, getDossier } from "@/lib/api";

export const dynamic = "force-dynamic";

const HEADERS = { "Cache-Control": "no-store" };

/** Same-origin read for the dossier panel's polling; the token never leaves the server. */
export async function GET(_request: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  try {
    return Response.json(await getDossier(id), { headers: HEADERS });
  } catch (e) {
    const status = e instanceof ApiError && [401, 403, 404].includes(e.status) ? e.status : 502;
    return Response.json({ detail: "The dossier could not be read." }, { status, headers: HEADERS });
  }
}
