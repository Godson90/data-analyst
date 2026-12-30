"use client";

import { useId, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Textarea } from "@/components/ui/textarea";

export const REASON_MAX = 2000;
export const REASON_REQUIRED = "A reason is required to mark a case as not an exception";

/** Asks why a case is not an exception; the reason goes on the audit record. */
export function DismissDialog({
  open,
  onOpenChange,
  onSubmit,
  title = "Mark not an exception",
  description = "Record why this flag does not need further action.",
  required = REASON_REQUIRED,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSubmit: (reason: string) => void;
  title?: string;
  description?: string;
  required?: string;
}) {
  const [reason, setReason] = useState("");
  const hintId = useId();
  const fieldId = useId();
  const empty = reason.trim() === "";

  function change(next: boolean) {
    if (!next) setReason("");
    onOpenChange(next);
  }

  return (
    <Dialog open={open} onOpenChange={change}>
      <DialogContent className="sm:max-w-md">
        <form
          className="grid gap-4"
          onSubmit={(e) => {
            e.preventDefault();
            if (empty) return;
            onSubmit(reason.trim());
            change(false);
          }}
        >
          <DialogHeader>
            <DialogTitle>{title}</DialogTitle>
            <DialogDescription>{description}</DialogDescription>
          </DialogHeader>
          <div className="grid gap-1.5">
            <label htmlFor={fieldId} className="text-sm font-medium">
              Reason
            </label>
            <Textarea
              id={fieldId}
              value={reason}
              maxLength={REASON_MAX}
              rows={4}
              autoFocus
              aria-describedby={hintId}
              onChange={(e) => setReason(e.target.value)}
              className="max-h-64 break-words"
            />
            <p id={hintId} className="text-xs text-muted-foreground">
              {empty ? required : `${reason.length} / ${REASON_MAX}`}
            </p>
          </div>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => change(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={empty}>
              {title}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
