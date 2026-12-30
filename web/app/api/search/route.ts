import { ApiError, getMe, listCases } from "@/lib/api";
import { shortIds } from "@/lib/format";

export const dynamic = "force-dynamic";

type Match = { type: "case" | "vendor" | "page"; label: string; href: string };

const LIMIT = 8;
const MAX_CASES = 5;
const HEADERS = { "Cache-Control": "no-store" };

/** Pages the palette can open; mirrors the sidebar's role rules (the API enforces access). */
function pagesFor(roles: readonly string[]): { label: string; href: string }[] {
  const has = (r: string) => roles.includes(r);
  const readsAll = has("supervisor") || has("oversight") || has("qa");
  return [
    { label: "Dashboard", href: "/" },
    ...(has("auditor") || has("supervisor") ? [{ label: "My queue", href: "/queue" }] : []),
    ...(readsAll ? [{ label: "All cases", href: "/cases" }] : []),
    ...(readsAll ? [{ label: "Referrals", href: "/referrals" }] : []),
    { label: "Analytics", href: "/analytics" },
    { label: "Vendors", href: "/vendors" },
    ...(readsAll ? [{ label: "Audit log", href: "/audit" }] : []),
  ];
}

export async function GET(request: Request) {
  const q = (new URL(request.url).searchParams.get("q") ?? "").trim().toLowerCase().slice(0, 100);
  try {
    const me = await getMe();
    const pages: Match[] = pagesFor(me.roles)
      .filter((p) => p.label.toLowerCase().includes(q))
      .map((p) => ({ type: "page", ...p }));
    if (q === "") return Response.json({ results: pages.slice(0, LIMIT) }, { headers: HEADERS });

    const cases = await listCases().catch((e: unknown) => {
      if (e instanceof ApiError && (e.status === 401 || e.status === 403)) throw e;
      return [];
    });
    const ids = shortIds(cases.map((c) => c.case_id));
    const caseMatches: Match[] = [];
    const vendors = new Map<string, Match>();
    for (const c of cases) {
      const short = ids.get(c.case_id) ?? c.case_id.slice(0, 8);
      const name = c.vendor_name ?? "";
      if ([short, name, c.rule_id, c.entity_key].some((s) => s.toLowerCase().includes(q))) {
        caseMatches.push({
          type: "case",
          label: `${short} · ${name || c.entity_key} · ${c.rule_id}`,
          href: `/cases/${encodeURIComponent(c.case_id)}`,
        });
      }
      if (c.vendor_name && !vendors.has(c.entity_key) &&
          [name, c.entity_key].some((s) => s.toLowerCase().includes(q))) {
        vendors.set(c.entity_key, {
          type: "vendor",
          label: `${c.vendor_name} (${c.entity_key})`,
          href: `/vendors/${encodeURIComponent(c.entity_key)}`,
        });
      }
    }
    const results = [...caseMatches.slice(0, MAX_CASES), ...vendors.values(), ...pages].slice(0, LIMIT);
    return Response.json({ results }, { headers: HEADERS });
  } catch (e) {
    const status = e instanceof ApiError && (e.status === 401 || e.status === 403) ? e.status : 502;
    return Response.json({ results: [] }, { status, headers: HEADERS });
  }
}
