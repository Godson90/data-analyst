import { ApiError, fetchExport } from "@/lib/api";

export const dynamic = "force-dynamic";

const FILENAME_RE = /filename="(case-[0-9a-f]{12}-\d{8}T\d{6}Z\.zip)"/;
const PASSED_ON = [401, 403, 404];

/** Streams the case's workpaper export (a zip) through this origin so the API token stays server-side. */
export async function GET(_request: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  try {
    const upstream = await fetchExport(id);
    const name = FILENAME_RE.exec(upstream.headers.get("Content-Disposition") ?? "")?.[1] ?? "case-export.zip";
    return new Response(upstream.body, {
      headers: {
        "Content-Type": "application/zip",
        "Content-Disposition": `attachment; filename="${name}"`,
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
      },
    });
  } catch (e) {
    const passed = e instanceof ApiError && PASSED_ON.includes(e.status);
    const status = passed ? e.status : 502;
    const detail = passed ? (e.detail ?? "The export could not be built.") : "The export could not be built.";
    return Response.json({ detail }, { status, headers: { "Cache-Control": "no-store" } });
  }
}
