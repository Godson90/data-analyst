import Link from "next/link";
import { connection } from "next/server";
import { FlagBanner } from "@/components/flag-banner";
import { getMe } from "@/lib/api";

function greeting(hour: number): string {
  return hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";
}

// Placeholder until the dashboard is built (Task 6).
export default async function DashboardPage() {
  await connection();
  const me = await getMe();
  const first = me.display_name.split(" ")[0];
  return (
    <main className="mx-auto w-full max-w-6xl space-y-4 p-4">
      <h1 className="text-lg font-semibold">
        {greeting(new Date().getHours())}, {first}
      </h1>
      <FlagBanner />
      <Link className="text-sm underline underline-offset-2" href="/queue">
        Open my queue
      </Link>
    </main>
  );
}
