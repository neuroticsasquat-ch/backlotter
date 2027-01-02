import { useId, type ReactNode } from "react";
import { Link, useLocation } from "react-router";
import { useFollows } from "@/api/me";
import { useAuth } from "@/components/AuthContext";
import { SubscribeOffer } from "@/components/subscribe/SubscribeOffer";
import { Button } from "@/components/ui/button";
import { withNext } from "@/lib/safe-next";
import { useTimelineHint } from "@/lib/timeline-hint";

/** What the viewer may do with a follow button (FT-1, FT-20). Four resolved states: nobody is
 *  signed in, the account's address is not verified yet and so it can follow nothing, it is a
 *  **free account**, or it is entitled.
 *
 *  The fifth, `hinted`, is a wait rather than an answer: no account yet, but the timeline hint
 *  predicts a `free` or `ready` one and `/me` is in flight (NEU-1468, D-1468.4). Only the home
 *  page, the nav and the follow cue ({@link useShowFollowCue}, NEU-3086) act on it; every other
 *  surface treats it as `anonymous` until the account resolves. */
export type FollowAccess = "anonymous" | "hinted" | "unverified" | "free" | "ready";

/**
 * The **follow cue**: what following a film gets you, said on the film page where the choice is
 * made. It describes the film's own follow and nothing else, the only follow this page offers
 * (EF-16). Short and in plain words (NEU-3086, D-6): a newcomer should not have to work out what
 * "moves" or "comes home" means.
 *
 * **Ordinary text under the control**, never a `title` or an `aria-describedby`, so a signed-out
 * visitor reads it, and they are exactly who needs to be told what the button is for. Someone who
 * already follows something knows, so it is not shown to them ({@link useShowFollowCue}).
 */
export const FOLLOW_CUE =
  "Find out when this film gets a date, changes it, or can be watched at home.";

// The hook belongs beside the states it describes, as `useAuth` does in AuthContext.
// eslint-disable-next-line react-refresh/only-export-components -- hook beside its components
export function useFollowAccess(): FollowAccess {
  const { user, resolving } = useAuth();
  const hint = useTimelineHint();
  // A cached account wins over the hint, whatever it says.
  if (user) {
    if (!user.email_verified) return "unverified";
    return user.entitled ? "ready" : "free";
  }
  // No account is also what the server render and the first client paint see, because the
  // account query never resolves during SSR — the buttons swap to their signed-in state with
  // the rest of the account UI, not before it. The hint only says what to show meanwhile, and
  // only while a read is actually in flight: one that failed or answered 401 is anonymous.
  return hint && resolving ? "hinted" : "anonymous";
}

/**
 * Whether the film page shows the {@link FOLLOW_CUE} (NEU-3086, D-7): to people who follow
 * nothing, by what they follow now, of any kind. Nothing records whether someone ever followed.
 *
 * - `anonymous` and `unverified`: shown. Neither can follow yet, and both need telling.
 * - `hinted`: hidden. The hint predicts a reader who can follow, and most likely does.
 *   The server sees only `anonymous` and `hinted`, which the timeline hint already tells apart,
 *   and a request with the hint bypasses the edge cache (ADR-0029), so the two renders never mix.
 * - `free` and `ready`: shown only once the follow list has come back empty. Loading or failed,
 *   hidden, so the line never flashes for a reader who turns out to follow things. The list is
 *   the one the Follow button already reads, so this costs no request, and the optimistic update on a first
 *   follow or last unfollow moves the cue with the button.
 */
// eslint-disable-next-line react-refresh/only-export-components -- hook beside its components
export function useShowFollowCue(): boolean {
  const access = useFollowAccess();
  const follows = useFollows();
  if (access === "anonymous" || access === "unverified") return true;
  if (access === "hinted") return false;
  return follows.data?.items.length === 0;
}

/** The anonymous state: the same button, pointing at the free account it needs first (FT-18).
 *  `next` is the page the visitor is on, so the verification link brings them back to the film
 *  they were reading. The signup page links on to sign in, with the same `next`. */
export function SignUpToggle({ label, name }: { label: string; name: string }) {
  const { pathname, search } = useLocation();
  return (
    <Button asChild size="tap" variant="outline">
      <Link to={withNext("/signup", pathname + search)} aria-label={name}>
        {label}
      </Link>
    </Button>
  );
}

/**
 * The frame for a **locked** feature: what a free account is shown *instead of* something only
 * the subscription gives. It is never an account that is locked (ADR-0039).
 *
 * The heading and the explanation are the caller's, because they name the feature. The offer is
 * shared: *Subscribe*, or the waitlist until it is on sale ({@link SubscribeOffer}).
 */
export function LockedPanel({
  heading,
  headingLevel: Heading = "h1",
  children,
}: {
  heading: string;
  /** `h1` where the panel is the whole page, `h2` where it is a section of one. */
  headingLevel?: "h1" | "h2";
  children: ReactNode;
}) {
  const headingId = useId();
  return (
    <section
      aria-labelledby={headingId}
      className="rounded-lg border border-border bg-muted/40 p-6"
    >
      <Heading id={headingId} className="text-lg font-semibold text-foreground">
        {heading}
      </Heading>
      {children}
      <SubscribeOffer />
    </section>
  );
}
