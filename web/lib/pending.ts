import type { CaseDetail, CaseState, Me } from "./api";

/** A case action held back for the undo window before it is sent to the API. */
export type PendingAction = (
  | { kind: "disposition"; state: CaseState; reason: string }
  | { kind: "referral"; reason: string }
  | { kind: "reassign"; assignee: string }
) & {
  label: string;
  /** The independence statement for this case must list the parties checked. */
  partiesRequired?: boolean;
};

/** Mirrors api/main.py PARTIES_REQUIRED_RULES. */
export const partiesRequired = (ruleId: string): boolean => ruleId === "VEND_EMP";

export type CommitFailure = { status: number; message: string };
export type CommitResult = { ok: true; case: CaseDetail } | ({ ok: false } & CommitFailure);

export const SAVE_FAILED = "The change could not be saved.";

type Entry = {
  token: number;
  caseId: string;
  action: PendingAction;
  timer: ReturnType<typeof setTimeout> | null;
  onSend?: () => void;
};

export type PendingStore = ReturnType<typeof createPendingStore>;

/**
 * Optimistic case actions with an undo window. `schedule` shows the action at once
 * (via `pendingFor`) and sends it after `delayMs`; `undo` drops it unsent; `flushAll`
 * sends everything now. `onSend` fires when the undo window closes (timer or flush). A failed send drops the optimistic state and calls `onError`.
 * Actions on one case are sent in the order they were taken.
 */
export function createPendingStore({
  delayMs = 5000,
  commit,
  onError,
}: {
  delayMs?: number;
  commit: (caseId: string, action: PendingAction) => Promise<CommitResult>;
  onError?: (caseId: string, action: PendingAction, failure: CommitFailure) => void;
}) {
  let nextToken = 1;
  /** Scheduled or in-flight entries, oldest first. */
  let entries: Entry[] = [];
  const chains = new Map<string, Promise<void>>();
  const listeners = new Set<() => void>();

  const notify = () => listeners.forEach((l) => l());

  function remove(token: number) {
    const before = entries.length;
    entries = entries.filter((e) => e.token !== token);
    if (entries.length !== before) notify();
  }

  function send(entry: Entry): Promise<void> {
    if (entry.timer !== null) {
      clearTimeout(entry.timer);
      entry.timer = null;
      entry.onSend?.();
    }
    const prior = chains.get(entry.caseId) ?? Promise.resolve();
    const run = prior.then(async () => {
      let result: CommitResult;
      try {
        result = await commit(entry.caseId, entry.action);
      } catch {
        result = { ok: false, status: 0, message: SAVE_FAILED };
      }
      remove(entry.token);
      if (!result.ok) onError?.(entry.caseId, entry.action, { status: result.status, message: result.message });
    });
    chains.set(entry.caseId, run);
    void run.then(() => {
      if (chains.get(entry.caseId) === run) chains.delete(entry.caseId);
    });
    return run;
  }

  const actionsFor = (caseId: string): PendingAction[] =>
    entries.filter((e) => e.caseId === caseId).map((e) => e.action);

  return {
    schedule(caseId: string, action: PendingAction, hooks: { onSend?: () => void } = {}): number {
      const entry: Entry = { token: nextToken++, caseId, action, timer: null, onSend: hooks.onSend };
      entry.timer = setTimeout(() => void send(entry), delayMs);
      entries = [...entries, entry];
      notify();
      return entry.token;
    },

    /** Drops the action unsent. False when it was already sent (or is unknown). */
    undo(token: number): boolean {
      const entry = entries.find((e) => e.token === token);
      if (!entry || entry.timer === null) return false;
      clearTimeout(entry.timer);
      remove(token);
      return true;
    },

    async flushAll(): Promise<void> {
      const waiting = entries.filter((e) => e.timer !== null);
      await Promise.all([...waiting.map(send), ...chains.values()]);
    },

    /** The latest action on this case still waiting or being sent, if any. */
    pendingFor(caseId: string): PendingAction | undefined {
      return actionsFor(caseId).at(-1);
    },

    /** Every action on this case still waiting or being sent, oldest first. */
    actionsFor,

    hasPending(): boolean {
      return entries.length > 0;
    },

    /** Snapshot that changes identity whenever pending state changes (for useSyncExternalStore). */
    snapshot(): readonly unknown[] {
      return entries;
    },

    subscribe(listener: () => void): () => void {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
  };
}

/** The case as it will be once its pending actions are saved. */
export function applyPending(c: CaseDetail, actions: PendingAction[], actor: string): CaseDetail {
  let out = c;
  for (const a of actions) {
    if (a.kind === "disposition") {
      out = { ...out, state: a.state, confirmed_by: a.state === "confirmed" ? actor : out.confirmed_by };
    } else if (a.kind === "referral") {
      // Two supervisors sign off: the first moves the case to pending_second, the second approves it.
      const approvals = [...(out.referral_approvals ?? []), { approver: actor, created_at: new Date().toISOString() }];
      out =
        out.state === "referral_pending_second"
          ? { ...out, state: "referral_approved", referred_by: actor, referral_approvals: approvals }
          : { ...out, state: "referral_pending_second", referral_approvals: approvals };
    } else {
      out = { ...out, assignees: [a.assignee] };
    }
  }
  return out;
}

/** Whether `me` may change this case's state or write notes on it (the API decides for real). */
export function canWorkCase(me: Me, c: Pick<CaseDetail, "assignees">): boolean {
  if (me.roles.includes("supervisor")) return true;
  return me.roles.includes("auditor") && c.assignees.includes(me.user_id);
}
