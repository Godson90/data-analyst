"use client";

import { Notice } from "@/components/notice";
import { Button } from "@/components/ui/button";

/** Segment error boundary: a render failure shows a neutral notice instead of a blank page. */
export default function AppError({ reset }: { error: Error & { digest?: string }; reset: () => void }) {
  return (
    <main className="mx-auto w-full max-w-xl space-y-3 p-6">
      <Notice title="Something went wrong">This page could not be shown. Nothing was changed. Try again, or reload the page.</Notice>
      <Button variant="outline" onClick={() => reset()}>
        Try again
      </Button>
    </main>
  );
}
