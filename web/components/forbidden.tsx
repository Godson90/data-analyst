import Link from "next/link";

/** Polite 403 for a page the caller's role cannot use; the API enforces the same rule. */
export function Forbidden({ what }: { what: string }) {
  return (
    <main className="mx-auto w-full max-w-xl space-y-3 p-6">
      <h1 className="text-lg font-semibold">You do not have access to {what}</h1>
      <p className="text-sm text-muted-foreground">
        Your role does not include this page. If you think that is a mistake, ask a supervisor.
      </p>
      <Link className="text-sm underline underline-offset-2" href="/">
        Back to the dashboard
      </Link>
    </main>
  );
}
