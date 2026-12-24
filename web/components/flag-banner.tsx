import { Alert, AlertDescription } from "@/components/ui/alert";

export function FlagBanner() {
  return (
    <Alert role="note">
      <AlertDescription>
        Flags are anomalies that require auditor verification. They are not findings of wrongdoing.
      </AlertDescription>
    </Alert>
  );
}
