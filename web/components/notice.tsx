import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";

export function Notice({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <Alert variant="destructive" role="alert">
      <AlertTitle>{title}</AlertTitle>
      <AlertDescription>{children}</AlertDescription>
    </Alert>
  );
}
