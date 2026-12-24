"use client";

import { useTransition } from "react";
import { switchDevUser } from "@/app/actions";

export type DevUserOption = { user_id: string; label: string };

/** Dev-only control (rendered by the header only when APP_ENV=dev). */
export function DevUserSwitcher({ users, current }: { users: DevUserOption[]; current: string }) {
  const [pending, start] = useTransition();
  return (
    <label className="flex items-center gap-2 text-xs text-muted-foreground">
      <span className="rounded bg-amber-500/15 px-1.5 py-0.5 font-medium text-amber-700 dark:text-amber-300">DEV</span>
      <span className="sr-only">Act as user</span>
      <select
        className="h-8 rounded-md border border-input bg-background px-2 text-xs text-foreground"
        value={current}
        disabled={pending}
        onChange={(e) => {
          const id = e.target.value;
          start(() => switchDevUser(id));
        }}
      >
        {users.map((u) => (
          <option key={u.user_id} value={u.user_id}>
            {u.label}
          </option>
        ))}
      </select>
    </label>
  );
}
