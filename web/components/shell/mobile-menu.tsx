"use client";

import { useTransition } from "react";
import { CheckIcon, MoonIcon, MoreHorizontalIcon, SunIcon } from "lucide-react";
import { useTheme } from "next-themes";
import { switchDevUser } from "@/app/actions";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import type { DevUserOption } from "./dev-user-switcher";

/**
 * Below sm the header keeps only the sidebar trigger, search and this menu: the theme
 * toggle and (in dev) the user switcher live behind "⋯" so the bar can never overflow.
 */
export function MobileMenu({ devUsers, current }: { devUsers: DevUserOption[] | null; current: string | null }) {
  const { resolvedTheme, setTheme } = useTheme();
  const [pending, start] = useTransition();
  const next = resolvedTheme === "light" ? "dark" : "light";
  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        render={<Button variant="ghost" size="icon" className="size-11" aria-label="More options" />}
      >
        <MoreHorizontalIcon aria-hidden />
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-64">
        <DropdownMenuGroup>
          <DropdownMenuItem className="min-h-11" onClick={() => setTheme(next)}>
            {next === "dark" ? <MoonIcon aria-hidden /> : <SunIcon aria-hidden />}
            Switch to {next} theme
          </DropdownMenuItem>
        </DropdownMenuGroup>
        {devUsers && (
          <>
            <DropdownMenuSeparator />
            <DropdownMenuGroup>
              <DropdownMenuLabel>
                <span className="mr-1.5 rounded bg-amber-500/15 px-1.5 py-0.5 font-medium text-amber-700 dark:text-amber-300">
                  DEV
                </span>
                Act as user
              </DropdownMenuLabel>
              {devUsers.map((u) => (
                <DropdownMenuItem
                  key={u.user_id}
                  className="min-h-11"
                  disabled={pending}
                  onClick={() => {
                    if (u.user_id !== current) start(() => switchDevUser(u.user_id));
                  }}
                >
                  <span className="flex-1 truncate">{u.label}</span>
                  {u.user_id === current && <CheckIcon aria-label="Current user" />}
                </DropdownMenuItem>
              ))}
            </DropdownMenuGroup>
          </>
        )}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
