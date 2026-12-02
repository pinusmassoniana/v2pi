import { useQueryClient } from "@tanstack/react-query";
import { Outlet, useRouterState } from "@tanstack/react-router";
import { useLayoutEffect, useRef } from "react";
import { setScreenScoped, useNetworkScope } from "../../api/scope";
import { queries } from "../../api/keys";
import { usePolledQuery } from "../../api/live";
import { useUnsavedEditsBlocker } from "../guard";
import { sectionForPath, titleForPath } from "../nav";
import { BottomTabBar } from "./BottomTabBar";
import { CommandPalette } from "./CommandPalette";
import { ErrorBoundary } from "./ErrorBoundary";
import { LogoutButton } from "./LogoutButton";
import { NetSwitcher, SCOPED_PATHS } from "./NetSwitcher";
import { OfflineBanner, useStatusUnreachable } from "./OfflineBanner";
import { SegmentedTabs } from "./SegmentedTabs";
import { Sidebar } from "./Sidebar";
import { Topbar } from "./Topbar";

export const STATUS_POLL_MS = 3_000;

export function Shell() {
  // The shell is the one polling owner for `status`; everyone else reads the cache.
  const status = usePolledQuery(queries.status(), STATUS_POLL_MS);
  const unreachable = useStatusUnreachable();
  useUnsavedEditsBlocker();
  const pathname = useRouterState({ select: (state) => state.location.pathname });
  const section = sectionForPath(pathname);
  // Only screens with the switcher talk to the chosen network; set before any child reads.
  const scopedScreen = SCOPED_PATHS.includes(pathname);
  setScreenScoped(scopedScreen);
  const [scope] = useNetworkScope();
  const effective = scopedScreen ? scope : 1;
  const queryClient = useQueryClient();
  const lastEffective = useRef(effective);
  useLayoutEffect(() => {
    if (lastEffective.current === effective) return;
    lastEffective.current = effective;
    // Every cached read belongs to the other network: drop it rather than show it under this one.
    void queryClient.resetQueries();
  }, [effective, queryClient]);

  return (
    <div className="min-h-dvh md:grid md:grid-cols-[232px_minmax(0,1fr)]">
      <Sidebar pathname={pathname} status={status.data} className="hidden md:flex" />
      <div className="flex min-w-0 flex-col pb-28 md:pb-0">
        <Topbar title={titleForPath(pathname)} status={status.data} stale={unreachable} />
        <OfflineBanner />
        <SegmentedTabs section={section} pathname={pathname} className="md:hidden" />
        <main className="mx-auto flex w-full max-w-[1400px] flex-1 flex-col gap-3 p-4 md:p-5">
          {/* Phone home for log out: the System section. xray-core's is the last card of Home › Overview. */}
          {section.id === "system" ? (
            <div className="flex justify-end md:hidden"><LogoutButton /></div>
          ) : null}
          {scopedScreen ? <NetSwitcher networks={status.data?.networks} /> : null}
          <ErrorBoundary resetKey={pathname}>
            <Outlet />
          </ErrorBoundary>
        </main>
      </div>
      <BottomTabBar pathname={pathname} className="md:hidden" />
      <CommandPalette />
    </div>
  );
}
