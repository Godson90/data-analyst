"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  BarChart3Icon,
  BuildingIcon,
  FolderIcon,
  GavelIcon,
  InboxIcon,
  LayoutDashboardIcon,
  ScrollTextIcon,
  type LucideIcon,
} from "lucide-react";
import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarGroup,
  SidebarGroupLabel,
  SidebarHeader,
  SidebarMenu,
  SidebarMenuBadge,
  SidebarMenuButton,
  SidebarMenuItem,
} from "@/components/ui/sidebar";
import { stateLabel } from "@/lib/format";

export type NavItem = { id: string; label: string; href: string; icon: LucideIcon };
export type NavSection = { label: string; items: NavItem[] };

/** The nav a set of roles can see. The API enforces access; this only hides dead ends. */
export function navSections(roles: readonly string[]): NavSection[] {
  const has = (r: string) => roles.includes(r);
  const readsAll = has("supervisor") || has("oversight") || has("qa");
  const work: NavItem[] = [
    { id: "dashboard", label: "Dashboard", href: "/", icon: LayoutDashboardIcon },
    ...(has("auditor") || has("supervisor")
      ? [{ id: "queue", label: "My queue", href: "/queue", icon: InboxIcon }]
      : []),
    ...(readsAll ? [{ id: "cases", label: "All cases", href: "/cases", icon: FolderIcon }] : []),
    ...(readsAll ? [{ id: "referrals", label: "Referrals", href: "/referrals", icon: GavelIcon }] : []),
  ];
  const insight: NavItem[] = [
    { id: "analytics", label: "Analytics", href: "/analytics", icon: BarChart3Icon },
    { id: "vendors", label: "Vendors", href: "/vendors", icon: BuildingIcon },
    ...(readsAll ? [{ id: "audit", label: "Audit log", href: "/audit", icon: ScrollTextIcon }] : []),
  ];
  return [
    { label: "WORK", items: work },
    { label: "INSIGHT", items: insight },
  ];
}

export function roleLabel(roles: readonly string[]): string {
  return roles.map(stateLabel).join(" / ") || "No role";
}

function isActive(pathname: string, href: string): boolean {
  return href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(`${href}/`);
}

export function AppSidebar({
  displayName,
  roles,
  openCount,
}: {
  displayName: string;
  roles: string[];
  openCount: number | null;
}) {
  const pathname = usePathname();
  return (
    <Sidebar>
      <SidebarHeader className="px-4 py-3">
        <span className="font-semibold tracking-tight">
          <span className="text-brand" aria-hidden>◆ </span>
          Audit Workbench
        </span>
      </SidebarHeader>
      <SidebarContent>
        {navSections(roles).map((section) => (
          <SidebarGroup key={section.label}>
            <SidebarGroupLabel className="text-[10px] tracking-widest">{section.label}</SidebarGroupLabel>
            <SidebarMenu>
              {section.items.map((item) => (
                <SidebarMenuItem key={item.id}>
                  <SidebarMenuButton
                    isActive={isActive(pathname, item.href)}
                    render={<Link href={item.href} />}
                  >
                    <item.icon aria-hidden />
                    <span>{item.label}</span>
                  </SidebarMenuButton>
                  {item.id === "queue" && openCount !== null && (
                    <SidebarMenuBadge className="bg-brand/20 text-foreground">{openCount}</SidebarMenuBadge>
                  )}
                </SidebarMenuItem>
              ))}
            </SidebarMenu>
          </SidebarGroup>
        ))}
      </SidebarContent>
      <SidebarFooter className="border-t border-sidebar-border px-4 py-3 text-sm">
        <span className="truncate">
          <span className="text-emerald-500" aria-hidden>● </span>
          {displayName} · {roleLabel(roles)}
        </span>
      </SidebarFooter>
    </Sidebar>
  );
}
