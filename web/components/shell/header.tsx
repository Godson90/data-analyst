import { SearchIcon } from "lucide-react";
import { DevUserSwitcher, type DevUserOption } from "@/components/shell/dev-user-switcher";
import { ThemeToggle } from "@/components/shell/theme-toggle";
import { SidebarTrigger } from "@/components/ui/sidebar";

export type DevSwitcherProps = { users: DevUserOption[]; current: string };

export function Header({ devSwitcher }: { devSwitcher: DevSwitcherProps | null }) {
  return (
    <header className="flex h-12 shrink-0 items-center gap-2 border-b border-border px-3">
      <SidebarTrigger aria-label="Toggle sidebar" />
      <div className="flex-1" />
      {/* Command palette trigger: placeholder until it is wired up (Task 9). */}
      <button
        type="button"
        disabled
        aria-label="Search cases and vendors (coming soon)"
        className="flex h-8 items-center gap-2 rounded-md border border-border px-3 text-xs text-muted-foreground"
      >
        <SearchIcon className="size-3.5" aria-hidden />
        <kbd className="font-sans">⌘K</kbd>
        <span>Search cases, vendors…</span>
      </button>
      <ThemeToggle />
      {devSwitcher && <DevUserSwitcher users={devSwitcher.users} current={devSwitcher.current} />}
    </header>
  );
}
