import { CommandPalette } from "@/components/shell/command-palette";
import { DevUserSwitcher, type DevUserOption } from "@/components/shell/dev-user-switcher";
import { ThemeToggle } from "@/components/shell/theme-toggle";
import { SidebarTrigger } from "@/components/ui/sidebar";

export type DevSwitcherProps = { users: DevUserOption[]; current: string };

export function Header({ devSwitcher }: { devSwitcher: DevSwitcherProps | null }) {
  return (
    <header className="flex h-12 shrink-0 items-center gap-2 border-b border-border px-3">
      <SidebarTrigger aria-label="Toggle sidebar" />
      <div className="flex-1" />
      <CommandPalette />
      <ThemeToggle />
      {devSwitcher && <DevUserSwitcher users={devSwitcher.users} current={devSwitcher.current} />}
    </header>
  );
}
