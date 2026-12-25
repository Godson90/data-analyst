"use client";

import { Component, Suspense, type ReactNode } from "react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";

function PanelError() {
  return (
    <p role="alert" className="text-sm text-muted-foreground">
      This panel couldn&apos;t load. Other data is unaffected.
    </p>
  );
}

class Boundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  render() {
    return this.state.failed ? <PanelError /> : this.props.children;
  }
}

/**
 * A dashboard card whose body loads on its own: a failure (or a slow API) in one
 * panel shows inline in that panel and never blanks the page.
 */
export function Panel({
  title,
  subtitle,
  error = false,
  className,
  skeletonClassName = "h-24",
  children,
}: {
  title: string;
  subtitle?: string;
  error?: boolean;
  className?: string;
  skeletonClassName?: string;
  children: ReactNode;
}) {
  return (
    <Card size="sm" className={cn("min-w-0", className)}>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
        {subtitle && <CardDescription>{subtitle}</CardDescription>}
      </CardHeader>
      <CardContent>
        {error ? (
          <PanelError />
        ) : (
          <Boundary>
            <Suspense fallback={<Skeleton className={cn("w-full", skeletonClassName)} />}>{children}</Suspense>
          </Boundary>
        )}
      </CardContent>
    </Card>
  );
}
