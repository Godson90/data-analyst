"use client";

import { CheckIcon, ChevronDownIcon } from "lucide-react";
import { buttonVariants } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import type { UserInfo } from "@/lib/api";
import { cn } from "@/lib/utils";

/** Supervisor menu: hand the case to one auditor (replaces the current assignees). */
export function ReassignMenu({
  users,
  assignees,
  onReassign,
}: {
  users: UserInfo[];
  assignees: string[];
  onReassign: (user: UserInfo) => void;
}) {
  const auditors = users.filter((u) => u.roles.includes("auditor"));
  const sole = assignees.length === 1 ? assignees[0] : null;
  return (
    <DropdownMenu>
      <DropdownMenuTrigger className={cn(buttonVariants({ variant: "outline" }), "max-sm:min-h-11 max-sm:flex-1")} disabled={auditors.length === 0}>
        Reassign
        <ChevronDownIcon aria-hidden />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-56">
        <DropdownMenuGroup>
          <DropdownMenuLabel>Assign to</DropdownMenuLabel>
          {auditors.map((u) => (
            <DropdownMenuItem key={u.user_id} disabled={u.user_id === sole} onClick={() => onReassign(u)}>
              <span className="flex-1 truncate">{u.display_name}</span>
              {u.user_id === sole && <CheckIcon aria-label="Current assignee" />}
            </DropdownMenuItem>
          ))}
        </DropdownMenuGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
