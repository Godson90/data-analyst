import { connection } from "next/server";
import { IndependenceProvider } from "@/components/case/independence-dialog";
import { PendingProvider } from "@/components/case/pending-provider";
import { Freshness } from "@/components/shell/freshness";
import { AppSidebar } from "@/components/shell/app-sidebar";
import { Header, type DevSwitcherProps } from "@/components/shell/header";
import { Notice } from "@/components/notice";
import { SidebarProvider } from "@/components/ui/sidebar";
import { ApiError, getMe, listCases, listUsers, type Me } from "@/lib/api";
import { devTokens, getSession } from "@/lib/session";

function FullPageNotice({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <main className="mx-auto flex min-h-screen w-full max-w-xl flex-col justify-center p-6">
      <Notice title={title}>{children}</Notice>
    </main>
  );
}

const OPEN_STATES = new Set(["open", "needs_follow_up"]);

/** Open cases assigned to the caller; null when it cannot be worked out. */
async function openCount(me: Me): Promise<number | null> {
  try {
    const cases = await listCases();
    return cases.filter((c) => OPEN_STATES.has(c.state) && c.assignees.includes(me.user_id)).length;
  } catch {
    return null;
  }
}

async function devSwitcher(currentUser: string | null): Promise<DevSwitcherProps | null> {
  const tokens = devTokens();
  if (!tokens || currentUser === null) return null;
  let names = new Map<string, string>();
  try {
    names = new Map((await listUsers()).map((u) => [u.user_id, u.display_name]));
  } catch {
    // labels fall back to the user id
  }
  return {
    current: currentUser,
    users: Object.keys(tokens).map((id) => ({
      user_id: id,
      label: names.has(id) ? `${names.get(id)} (${id})` : id,
    })),
  };
}

export default async function AppLayout({ children }: { children: React.ReactNode }) {
  await connection(); // request-time only; never prerender at build
  const session = await getSession();
  if (!session) {
    return (
      <FullPageNotice title="Not signed in">No credentials are configured for this session.</FullPageNotice>
    );
  }

  let me: Me;
  try {
    me = await getMe();
  } catch (e) {
    if (e instanceof ApiError && e.status === 401) {
      return (
        <FullPageNotice title="Session expired">
          Your session has expired; reload to sign in again.
        </FullPageNotice>
      );
    }
    return (
      <FullPageNotice title="Service unavailable">
        The case service could not be reached. Try again shortly.
      </FullPageNotice>
    );
  }

  const [count, dev] = await Promise.all([openCount(me), devSwitcher(session.devUser)]);

  return (
    <IndependenceProvider>
      <PendingProvider>
        <Freshness />
        <SidebarProvider>
          <AppSidebar displayName={me.display_name} roles={me.roles} openCount={count} />
          <div className="flex min-w-0 flex-1 flex-col">
            <Header devSwitcher={dev} />
            {children}
          </div>
        </SidebarProvider>
      </PendingProvider>
    </IndependenceProvider>
  );
}
