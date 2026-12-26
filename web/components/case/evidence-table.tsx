import type { Evidence, EvidencePayment } from "@/lib/api";
import { safeMoney } from "@/lib/format";
import { cn } from "@/lib/utils";

const MATCH = "rounded-sm bg-amber-100 px-1 text-amber-900 dark:bg-amber-950 dark:text-amber-300";

type Column = { label: string; field: keyof EvidencePayment; numeric?: boolean };
const COLUMNS: Column[] = [
  { label: "Payment", field: "payment_id" },
  { label: "Date", field: "pay_date" },
  { label: "Invoice", field: "invoice_no" },
  { label: "Amount", field: "amount", numeric: true },
  { label: "Agency", field: "agency" },
  { label: "PO", field: "po_id" },
  { label: "Cardholder", field: "cardholder_id" },
];

/** Whether any payment cell will be highlighted (TIN or address matches have no column). */
export function hasHighlights(evidence: Evidence): boolean {
  return evidence.payments.length > 0 && COLUMNS.some((c) => evidence.matching_fields.includes(c.field));
}

/** Field names only: the matched values (bank account, address, phone) are never shown. */
const FIELD_NAME: Record<string, string> = {
  address: "address",
  bank_account: "bank account",
  phone: "phone",
};

function list(words: string[]): string {
  if (words.length <= 1) return words.join("");
  return `${words.slice(0, -1).join(", ")} and ${words.at(-1)}`;
}

function cellText(p: EvidencePayment, col: Column): string {
  const v = p[col.field];
  if (v === null || v === "") return "—";
  return col.numeric ? safeMoney(v) : v;
}

/** One sentence on what linked the vendor to an employee (VEND_EMP) or an exclusion list (EXCL_MATCH). */
function MatchSummary({ evidence }: { evidence: Evidence }) {
  if (evidence.vendor && evidence.employee) {
    const fields = list(evidence.matching_fields.map((f) => FIELD_NAME[f] ?? f.replace(/_/g, " ")));
    return (
      <p className="text-sm">
        Vendor {evidence.vendor.vendor_id} · {evidence.vendor.name} shares {fields || "no recorded fields"} with
        employee {evidence.employee.employee_id}
      </p>
    );
  }
  if (evidence.exclusion) {
    const basis = evidence.exclusion.basis === "tin" ? "TIN" : "name";
    return (
      <p className="text-sm">
        Listed on {evidence.exclusion.source} as {evidence.exclusion.listed_name} · matched on {basis}
      </p>
    );
  }
  return null;
}

/** The payments behind a flag; cells in a matching field are highlighted. */
export function EvidenceTable({ evidence }: { evidence: Evidence }) {
  const matching = new Set(evidence.matching_fields);
  return (
    <div className="space-y-3">
      <MatchSummary evidence={evidence} />
      {evidence.payments.length === 0 ? (
        <p className="text-sm text-muted-foreground">No payments are linked to this flag.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm tabular-nums">
            <thead>
              <tr className="border-b text-left text-xs text-muted-foreground">
                {COLUMNS.map((col) => (
                  <th key={col.field} scope="col" className={cn("px-2 py-1.5 font-medium", col.numeric && "text-right")}>
                    {col.label}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {evidence.payments.map((p) => (
                <tr key={p.payment_id} id={`payment-${p.payment_id}`} className="border-b last:border-0 target:bg-muted data-[cited=true]:bg-muted">
                  {COLUMNS.map((col) => {
                    const hit = matching.has(col.field);
                    return (
                      <td key={col.field} className={cn("px-2 py-1.5 whitespace-nowrap", col.numeric && "text-right")}>
                        <span className={cn(hit && MATCH)} data-match={hit || undefined}>
                          {cellText(p, col)}
                        </span>
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
