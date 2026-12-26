import { ApiError, fetchDocument } from "@/lib/api";

export const dynamic = "force-dynamic";

/** Streams a case document's PDF through this origin so the API token stays server-side. */
export async function GET(_request: Request, { params }: { params: Promise<{ id: string; docId: string }> }) {
  const { id, docId } = await params;
  try {
    const upstream = await fetchDocument(id, docId);
    return new Response(upstream.body, {
      headers: {
        "Content-Type": "application/pdf",
        "Content-Disposition": `inline; filename="${docId}.pdf"`,
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
      },
    });
  } catch (e) {
    const status = e instanceof ApiError && [401, 403, 404].includes(e.status) ? e.status : 502;
    return Response.json({ detail: status === 404 ? "Not found" : "The document could not be read." }, {
      status,
      headers: { "Cache-Control": "no-store" },
    });
  }
}
