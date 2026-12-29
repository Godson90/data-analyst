"use client";

import { createContext, useCallback, useContext, useId, useRef, useState, type ReactNode } from "react";
import { recordIndependence } from "@/app/actions";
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
import { REASON_MAX } from "./dismiss-dialog";

/** The API's 409 detail when the caller has not yet recorded a statement on the case. */
export const INDEPENDENCE_REQUIRED = "Independence statement required";
const ALREADY_RECORDED = "Independence statement already recorded";
const PARTIES_MAX = 50;
const PARTY_MAX = 200;

type Outcome = { ok: boolean; status?: number; message?: string };

export function needsIndependence(r: Outcome): boolean {
  return !r.ok && r.status === 409 && r.message === INDEPENDENCE_REQUIRED;
}

const parties = (text: string) =>
  text
    .split("\n")
    .map((s) => s.trim())
    .filter(Boolean);

/**
 * Asks the caller to state that they are independent of the case's parties. Statements are
 * append-only (one per user per case), so an "already recorded" answer counts as done.
 */
export function IndependenceDialog({
  open,
  caseId,
  partiesRequired = false,
  onDone,
}: {
  open: boolean;
  caseId: string;
  /** Vendor–employee cases must list the parties checked (the API answers 422 otherwise). */
  partiesRequired?: boolean;
  onDone: (recorded: boolean) => void;
}) {
  const [statement, setStatement] = useState("");
  const [partyText, setPartyText] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const statementId = useId();
  const partiesId = useId();
  const partiesHint = useId();
  const list = parties(partyText);
  const ready = statement.trim() !== "" && (!partiesRequired || list.length > 0) && list.length <= PARTIES_MAX;

  function close(recorded: boolean) {
    setStatement("");
    setPartyText("");
    setError(null);
    onDone(recorded);
  }

  async function submit() {
    if (!ready || saving) return;
    setSaving(true);
    setError(null);
    const result = await recordIndependence(caseId, statement.trim(), list);
    setSaving(false);
    if (result.ok || (result.status === 409 && result.message === ALREADY_RECORDED)) close(true);
    else setError(result.message);
  }

  return (
    <Dialog open={open} onOpenChange={(next) => !next && close(false)}>
      <DialogContent className="sm:max-w-lg">
        <form
          className="grid gap-4"
          onSubmit={(e) => {
            e.preventDefault();
            void submit();
          }}
        >
          <DialogHeader>
            <DialogTitle>Independence statement</DialogTitle>
            <DialogDescription>
              Before your first change to this case, confirm that you are independent of the parties involved. The
              statement is saved with the case and cannot be edited.
            </DialogDescription>
          </DialogHeader>
          <div className="grid gap-1.5">
            <label htmlFor={statementId} className="text-sm font-medium">
              Statement
            </label>
            <Textarea
              id={statementId}
              value={statement}
              maxLength={REASON_MAX}
              rows={3}
              autoFocus
              placeholder="I have no personal, financial or professional relationship with the parties to this case."
              onChange={(e) => setStatement(e.target.value)}
              className="max-h-48 break-words"
            />
          </div>
          <div className="grid gap-1.5">
            <label htmlFor={partiesId} className="text-sm font-medium">
              Parties checked (one per line)
            </label>
            <Textarea
              id={partiesId}
              value={partyText}
              rows={3}
              aria-describedby={partiesHint}
              onChange={(e) => setPartyText(e.target.value)}
              className="max-h-48 break-words"
            />
            <p id={partiesHint} className="text-xs text-muted-foreground">
              {partiesRequired
                ? "Required for this case: list the vendor and employee records you checked."
                : `Optional. Up to ${PARTIES_MAX} entries of ${PARTY_MAX} characters.`}
            </p>
          </div>
          {error && (
            <p role="alert" className="text-sm text-destructive">
              {error}
            </p>
          )}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => close(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={!ready || saving}>
              Record statement
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

type Ask = { seq: number; caseId: string; partiesRequired: boolean; resolve: (recorded: boolean) => void };
type AskFn = (caseId: string, opts?: { partiesRequired?: boolean }) => Promise<boolean>;

const IndependenceContext = createContext<AskFn | null>(null);

/** Hosts the one independence dialog; actions anywhere below can ask for a statement. */
export function IndependenceProvider({ children }: { children: ReactNode }) {
  const [queue, setQueue] = useState<Ask[]>([]);
  const seq = useRef(0);
  const ask = useCallback<AskFn>((caseId, opts) => {
    const n = ++seq.current;
    return new Promise<boolean>((resolve) =>
      setQueue((q) => [...q, { seq: n, caseId, partiesRequired: Boolean(opts?.partiesRequired), resolve }]),
    );
  }, []);
  const current = queue[0];
  return (
    <IndependenceContext.Provider value={ask}>
      {children}
      {current && (
        <IndependenceDialog
          key={current.seq}
          open
          caseId={current.caseId}
          partiesRequired={current.partiesRequired}
          onDone={(recorded) => {
            current.resolve(recorded);
            setQueue((q) => q.slice(1));
          }}
        />
      )}
    </IndependenceContext.Provider>
  );
}

/**
 * Runs a case action; if the API answers that an independence statement is required, opens the
 * dialog and, once a statement is recorded, retries the action once. Without a provider the
 * action simply runs.
 */
export function useIndependence() {
  const ask = useContext(IndependenceContext);
  return useCallback(
    async <T extends Outcome>(caseId: string, call: () => Promise<T>, opts?: { partiesRequired?: boolean }): Promise<T> => {
      const first = await call();
      if (!ask || !needsIndependence(first)) return first;
      return (await ask(caseId, opts)) ? call() : first;
    },
    [ask],
  );
}
