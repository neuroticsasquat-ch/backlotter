import { Link, useLocation } from "react-router";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AuthProvider, useAuth } from "@/components/AuthContext";
import { AccountMenu } from "@/components/layout/AccountMenu";
import { useBillingEnabled, useSignupPolicy } from "@/api/signup-policy";

// Module-level QueryClient for the public account island; persists across navigations
// within the public layout.
//
// SSR-safe by invariant: this singleton is shared across SSR requests in the same
// worker isolate, but the `["me"]` query never resolves during the server render pass,
// so no user-specific data is ever cached server-side (unlike spa-layout.tsx, whose
// client never instantiates on the server because that subtree is client-only).
//
// `refetchOnMount: "always"` matters because this island lives in a separate layout
// (and separate QueryClient) from the authed app where login happens. Without it, a
// `me=null` cached here while logged out would stay "fresh" for `staleTime`, so the
// header could keep showing "Log in" after the user authenticated in the SPA shell and
// navigated back. Forcing a refetch on every mount keeps the header in sync; the cold
// cache still yields a synchronous logged-out first paint (no hydration mismatch).
//
// Exported so the singleton-dependent tests can reset it between cases.
// eslint-disable-next-line react-refresh/only-export-components -- shared singleton, not a component
export const accountQueryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 5 * 60 * 1000,
      refetchOnWindowFocus: false,
      refetchOnMount: "always",
    },
  },
});

/**
 * Inner account area component. Consumes `useAuth()` from an externally-supplied
 * `AuthProvider` + `QueryClientProvider`. Exported separately so tests can render
 * it with per-test providers without touching the module-level `moduleClient`.
 *
 * Renders the logged-out default (`!user`) synchronously — no loading skeleton —
 * so the first client paint matches the SSR default (no hydration mismatch).
 */
export function AccountArea({
  variant = "menu",
  separated = true,
}: {
  variant?: "menu" | "inline";
  /** The menu's rows open with a line that separates them from the nav links above them. False
   *  where the bottom bar has the nav links and the menu has none (NEU-3079, D-2). */
  separated?: boolean;
}) {
  const { user, logout } = useAuth();
  const rowsClass = separated ? "mt-1 flex flex-col border-t border-border pt-1" : "flex flex-col";
  // The hamburger's rows, 44 pixels tall as its nav rows are (NEU-3088 D-7).
  const itemClass =
    "block rounded px-3 py-3 text-sm text-muted-foreground hover:bg-muted hover:text-foreground";

  // The wide-viewport header folds all of this behind one avatar (see `AccountMenu` for
  // why), anonymous visitors included — for them the panel holds the one thing they can do.
  // The stacked rows below are the hamburger's, where a dropdown inside a dropdown would be
  // absurd and the panel has the vertical room to list everything outright.
  if (variant === "inline") return <AccountMenu user={user} onLogout={logout} />;

  // The hamburger's version of the same offer. Previously this rendered nothing at all when
  // logged out, which left the site with no way into it (NEU-1407).
  if (!user) return <AnonymousMenuRows itemClass={itemClass} rowsClass={rowsClass} />;

  return (
    <div className={rowsClass}>
      <span className="px-3 py-2 text-sm text-foreground">{user.display_name}</span>
      {/* Hidden rather than rendered dead for an account without access (D-41): the follow
          buttons on a film page are the surface that argues for the subscription, and they do
          it in context. A nav entry that only ever leads to a locked panel would not. What such
          an account gets here is the way to buy one, once it is on sale (SB-15). */}
      {/* No way back into `/welcome` here (IO-13): imports start from Settings. */}
      {user.entitled && (
        <Link to="/me/follows" className={itemClass}>
          Follows
        </Link>
      )}
      {!user.entitled && <LockedOfferRow itemClass={itemClass} />}
      {/* Not gated: the address and password on that page belong to every signed-in
          account, and it is the one place an account without a grant can change them. */}
      <Link to="/me/settings" className={itemClass}>
        Settings
      </Link>
      {user.is_admin && (
        <Link to="/admin/ingest" className={itemClass}>
          Admin
        </Link>
      )}
      <button onClick={() => logout()} className={`${itemClass} w-full text-left`}>
        Log out
      </button>
    </div>
  );
}

/** The hamburger's logged-out rows: `next` so signing in returns the reader to the page
 *  they were on, matching `SignInToggle` on the follow buttons.
 *
 *  *Subscribe* only once the policy is known to have billing on (SB-15), and until then "Join
 *  the waitlist" only once it is known to have the waitlist open (WL-19). These rows are in the
 *  server render, inside the closed `<details>`, but the policy query never runs there and the
 *  first client paint has a cold cache, so both renders leave the row out and it appears only
 *  after hydration. */
function AnonymousMenuRows({ itemClass, rowsClass }: { itemClass: string; rowsClass: string }) {
  const { pathname, search } = useLocation();
  const policy = useSignupPolicy().data;
  return (
    <div className={rowsClass}>
      <Link to={`/login?next=${encodeURIComponent(pathname + search)}`} className={itemClass}>
        Log in
      </Link>
      {policy?.billing_enabled ? (
        <SubscribeRow itemClass={itemClass} />
      ) : (
        policy?.waitlist_open && (
          <Link to="/waitlist" className={itemClass}>
            Join the waitlist
          </Link>
        )
      )}
    </div>
  );
}

/** A locked account's *Subscribe* row (SB-15). Its own component so that an entitled account's
 *  rows never read the policy. */
function LockedOfferRow({ itemClass }: { itemClass: string }) {
  return useBillingEnabled() ? <SubscribeRow itemClass={itemClass} /> : null;
}

function SubscribeRow({ itemClass }: { itemClass: string }) {
  return (
    <Link to="/subscribe" className={itemClass}>
      Subscribe
    </Link>
  );
}

/**
 * Self-contained account island. Wraps `QueryClientProvider` + `AuthProvider`
 * around `AccountArea` using the module-level `QueryClient`.
 *
 * Use this as the default export when embedding the island in a page that has
 * no existing React Query or Auth context (e.g. the public site header).
 */
export default function HeaderAccount({
  variant,
  separated,
}: { variant?: "menu" | "inline"; separated?: boolean } = {}) {
  return (
    <QueryClientProvider client={accountQueryClient}>
      <AuthProvider>
        <AccountArea variant={variant} separated={separated} />
      </AuthProvider>
    </QueryClientProvider>
  );
}
