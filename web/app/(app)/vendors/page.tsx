import Link from "next/link";
import { connection } from "next/server";
import { FlagBanner } from "@/components/flag-banner";
import { Forbidden } from "@/components/forbidden";
import { Notice } from "@/components/notice";
import { loadCases } from "@/components/queue/load";
import { flaggedCases, vendorExposure } from "@/lib/charts";
import { safeMoney } from "@/lib/format";

export default async function VendorsPage() {
  await connection();
  const res = await loadCases();
  if (!res.ok && res.forbidden) return <Forbidden what="vendors" />;
  const nameById = new Map<string, string | null>();
  if (res.ok) for (const c of res.cases) if (c.vendor_name) nameById.set(c.entity_key, c.vendor_name);
  const vendors = res.ok ? vendorExposure(flaggedCases(res.cases, {}), nameById, Number.MAX_SAFE_INTEGER) : [];
  return (
    <main className="mx-auto w-full max-w-6xl space-y-4 p-4">
      <div>
        <h1 className="text-lg font-semibold">Vendors</h1>
        <p className="text-sm text-muted-foreground">Ranked by flagged exposure, excluding cases marked not an exception.</p>
      </div>
      <FlagBanner />
      {!res.ok ? (
        <Notice title={res.title}>{res.body}</Notice>
      ) : (
        <div className="overflow-x-auto rounded-lg border">
          <table className="w-full text-sm">
            <caption className="sr-only">Vendors ranked by flagged exposure</caption>
            <thead className="border-b text-left text-xs text-muted-foreground">
              <tr>
                <th scope="col" className="h-8 w-10 px-2 font-medium">#</th>
                <th scope="col" className="h-8 px-2 font-medium">Vendor</th>
                <th scope="col" className="h-8 px-2 text-right font-medium">Flagged cases</th>
                <th scope="col" className="h-8 px-2 text-right font-medium">Flagged exposure</th>
              </tr>
            </thead>
            <tbody>
              {vendors.length === 0 && (
                <tr>
                  <td colSpan={4} className="px-2 py-8 text-center text-muted-foreground">No flagged vendors.</td>
                </tr>
              )}
              {vendors.map((v, i) => (
                <tr key={v.vendor_id} className="border-b last:border-0 hover:bg-muted/50">
                  <td className="px-2 py-1.5 tabular-nums text-muted-foreground">{i + 1}</td>
                  <td className="max-w-0 px-2 py-1.5 font-medium">
                    <Link href={`/vendors/${encodeURIComponent(v.vendor_id)}`} className="block truncate hover:underline">
                      {v.name ?? v.vendor_id}
                      {v.name && <span className="ml-2 font-normal text-muted-foreground">{v.vendor_id}</span>}
                    </Link>
                  </td>
                  <td className="px-2 py-1.5 text-right tabular-nums">{v.count}</td>
                  <td className="px-2 py-1.5 text-right tabular-nums">{safeMoney(v.amount)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </main>
  );
}
