import { ApiError, fetchExport } from "@/lib/api";

export const dynamic = "force-dynamic";

const FILENAME_RE = { zip: /filename="(case-[0-9a-f]{12}-\d{8}T\d{6}Z\.zip)"/, pdf: /filename="(case-[0-9a-f]{12}-\d{8}T\d{6}Z\.pdf)"/ };
const TYPES = { zip: "application/zip", pdf: "application/pdf" } as const;
const PASSED_ON = [401, 403, 404];

/**
 * Streams the case export through this origin so the API token stays server-side: the workpaper
 * PDF with `?format=pdf`, otherwise the evidence bundle zip. Any other format is refused here.
 */
export async function GET(request: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const requested = new URL(request.url).searchParams.get("format") ?? "zip";
  if (requested !== "zip" && requested !== "pdf") {
    return Response.json({ detail: "format must be zip or pdf" }, { status: 422, headers: { "Cache-Control": "no-store" } });
  }
  const format = requested;
  try {
    const upstream = await fetchExport(id, format);
    const name =
      FILENAME_RE[format].exec(upstream.headers.get("Content-Disposition") ?? "")?.[1] ?? `case-export.${format}`;
    return new Response(upstream.body, {
      headers: {
        "Content-Type": TYPES[format],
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
