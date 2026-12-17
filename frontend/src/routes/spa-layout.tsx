import { Outlet, useLocation } from "react-router";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import * as Sentry from "@sentry/react";
import { AuthProvider } from "@/components/AuthContext";
import { BottomBar } from "@/components/layout/BottomBar";
import { BottomBarContext, bottomBarShows } from "@/components/layout/bottom-bar";
import { GlobalHeader } from "@/components/layout/GlobalHeader";
import { GlobalFooter } from "@/components/layout/GlobalFooter";
import { SiteToaster } from "@/components/layout/SiteToaster";
import { VerifyEmailBanner } from "@/components/VerifyEmailBanner";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 5 * 60 * 1000,
      refetchOnWindowFocus: false,
    },
  },
});

// No server loader → this subtree is client-only. The server renders HydrateFallback;
// the client runs clientLoader on hydration, then mounts the providers + routes.
/* eslint-disable-next-line react-refresh/only-export-components -- route files intentionally export loader + meta alongside the component */
export async function clientLoader() {
  return null;
}
clientLoader.hydrate = true as const;

export function HydrateFallback() {
  return null;
}

export default function SpaLayout() {
  const { pathname } = useLocation();
  // The reader's own Follows, Import and Settings have the bottom bar; sign-in, the account
  // forms and admin do not (NEU-3079, D-5).
  const barShows = bottomBarShows("spa", pathname);
  return (
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <BottomBarContext value={barShows}>
          {/* Same chrome as the public site (header + footer + branding) so login,
              signup, and admin pages match the rest of the site. No search box under the
              header: these pages have never had one on a wide screen. */}
          <div
            className={`flex min-h-screen flex-col ${barShows ? "max-md:pb-(--bottom-bar-space)" : ""}`}
          >
            <GlobalHeader />
            {barShows && <BottomBar />}
            <VerifyEmailBanner />
            <main className="flex-1">
              <Sentry.ErrorBoundary
                fallback={<div>Something went wrong. Please refresh the page.</div>}
              >
                <Outlet />
              </Sentry.ErrorBoundary>
            </main>
            <GlobalFooter />
          </div>
        </BottomBarContext>
        <SiteToaster />
      </AuthProvider>
    </QueryClientProvider>
  );
}
