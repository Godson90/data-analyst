import Link from "next/link";
import { connection } from "next/server";
import { FlagBanner } from "@/components/flag-banner";
import { Notice } from "@/components/notice";
import { StateBadge } from "@/components/state-badge";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { ApiError, fetchCases, formatMoney, type CaseSummary } from "@/lib/cases";
import { apiConfig } from "@/lib/session";

export default async function QueuePage() {
  await connection(); // request-time only; never prerender at build
  const cfg = apiConfig();
  let cases: CaseSummary[] = [];
  let problem: { title: string; body: string } | null = null;
  if (!cfg) {
    problem = { title: "Not signed in", body: "No credentials are configured for this session." };
  } else {
    try {
      cases = await fetchCases(cfg.apiBase, cfg.token);
    } catch (e) {
      problem =
        e instanceof ApiError && e.status === 401
          ? { title: "Not signed in", body: "Your session was not accepted. Sign in and try again." }
          : { title: "Cases unavailable", body: "The case service could not be reached. Try again shortly." };
    }
  }

  return (
    <main className="mx-auto w-full max-w-6xl space-y-4 p-4">
      <h1 className="text-lg font-semibold">Case queue</h1>
      <FlagBanner />
      {problem ? (
        <Notice title={problem.title}>{problem.body}</Notice>
      ) : (
        <Table>
          <caption className="sr-only">Machine-flagged cases awaiting auditor review</caption>
          <TableHeader>
            <TableRow>
              <TableHead scope="col">Case</TableHead>
              <TableHead scope="col">Rule</TableHead>
              <TableHead scope="col">Entity</TableHead>
              <TableHead scope="col" className="text-right">Amount at risk</TableHead>
              <TableHead scope="col" className="text-right">Score</TableHead>
              <TableHead scope="col">State</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {cases.length === 0 && (
              <TableRow>
                <TableCell colSpan={6}>No cases in your queue.</TableCell>
              </TableRow>
            )}
            {cases.map((c) => (
              <TableRow key={c.case_id}>
                <TableCell>
                  <Link className="underline underline-offset-2" href={`/cases/${encodeURIComponent(c.case_id)}`}>
                    {c.case_id}
                  </Link>
                </TableCell>
                <TableCell>{c.rule_id}</TableCell>
                <TableCell>{c.entity_key}</TableCell>
                <TableCell className="text-right tabular-nums">{formatMoney(c.amount_at_risk)}</TableCell>
                <TableCell className="text-right tabular-nums">{c.score}</TableCell>
                <TableCell><StateBadge state={c.state} /></TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
    </main>
  );
}
