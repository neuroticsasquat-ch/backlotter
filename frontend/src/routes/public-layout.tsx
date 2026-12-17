import { Outlet, useLocation } from "react-router";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AuthProvider } from "@/components/AuthContext";
import { BottomBar } from "@/components/layout/BottomBar";
import { BottomBarContext, bottomBarShows } from "@/components/layout/bottom-bar";
import { GlobalHeader } from "@/components/layout/GlobalHeader";
import { GlobalFooter } from "@/components/layout/GlobalFooter";
import { SiteToaster } from "@/components/layout/SiteToaster";
import { SearchBox } from "@/components/search/SearchBox";
import { readTimelineHint, TimelineHintContext } from "@/lib/timeline-hint";
import type { Route } from "./+types/public-layout";

// Module-level QueryClient for the public layout. SSR-safe by the same invariant as
// HeaderAccount's account island: the `["me"]` query never resolves during the server
// render pass, so no user-specific data is cached server-side and the first client paint
// is the logged-out default (no hydration mismatch). The timeline hint below picks which
// logged-out shell that is, and the server and client read it from the same loader data. `refetchOnMount: "always"` keeps
// auth state fresh when navigating back from the SPA shell where login happens.
// eslint-disable-next-line react-refresh/only-export-components -- shared singleton, not a component
export const publicQueryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 5 * 60 * 1000,
      refetchOnWindowFocus: false,
      refetchOnMount: "always",
    },
  },
});

/**
 * Reads the timeline hint off the request and nothing else — no fetch, and no auth: the hint is
 * the browser's own prediction, not a session (NEU-1468, D-1468.3). It runs on the document
 * request and on every client navigation *into* this subtree, which is what lets the landing
 * after `/login` render the timeline skeleton; navigations within the subtree keep the answer,
 * because `["me"]` is warm by then and outranks it.
 */
// eslint-disable-next-line react-refresh/only-export-components -- route module: loader beside its component
export function loader({ request }: Route.LoaderArgs) {
  return { timelineHint: readTimelineHint(request.headers.get("Cookie")) };
}

/**
 * Public shell: GlobalHeader (sticky wordmark + nav/account menu), the routed page, then
 * GlobalFooter. Wide screens have the nav in the header and a search box in a strip below it.
 * Phones have the **bottom bar** instead, with the nav and a Search that fills the screen, on
 * every page here (NEU-3079, D-5), and the page ends with room for the whole footer above it.
 * Search is type-ahead only — picking a result navigates straight to that page (there is no
 * search results page).
 *
 * Wraps the subtree in QueryClient + Auth providers (so page content like the film
 * timeline's admin delink controls can read `useAuth`) and mounts the sonner Toaster.
 *
 * `loaderData` is optional only for tests that mount the layout under a plain router; without it
 * the hint falls back to the browser's cookie jar (`useTimelineHint`).
 */
export default function PublicLayout({
  loaderData,
}: {
  loaderData?: Route.ComponentProps["loaderData"];
}) {
  const barShows = bottomBarShows("public", useLocation().pathname);
  return (
    <QueryClientProvider client={publicQueryClient}>
      <TimelineHintContext value={loaderData?.timelineHint}>
        <AuthProvider>
          <BottomBarContext value={barShows}>
            <div
              className={`flex min-h-screen flex-col ${barShows ? "max-md:pb-(--bottom-bar-space)" : ""}`}
            >
              <GlobalHeader />
              {barShows && <BottomBar />}
              <div className="hidden border-b border-border md:block">
                <div className="mx-auto max-w-3xl px-4 py-3">
                  <SearchBox />
                </div>
              </div>
              <main className="flex-1">
                <Outlet />
              </main>
              <GlobalFooter />
            </div>
          </BottomBarContext>
          <SiteToaster />
        </AuthProvider>
      </TimelineHintContext>
    </QueryClientProvider>
  );
}
