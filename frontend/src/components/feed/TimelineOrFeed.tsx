import type { FeedDayResponse } from "@/api/types";
import { useFollowAccess } from "@/components/follow/access";
import { GlobalFeed } from "@/components/feed/GlobalFeed";
import { TimelinePage } from "@/components/feed/TimelinePage";

/**
 * What `/` renders, decided on the client (NEU-1354, D-12).
 *
 * The server render never resolves auth — the `["me"]` query is client-only, which is what keeps
 * `/` an anonymous-safe document (`routes/public-layout.tsx`). So the loader always loads the
 * global feed and this island decides what to do with it once the account lands:
 *
 * - **free** or **ready** — signed in with a verified address. Swap to their own feed.
 * - **hinted** — no account yet, but the timeline hint predicts one of those (NEU-1468,
 *   ADR-0026). The same page, which can only show its skeleton until the account lands, and is
 *   server-rendered that way, so the reader's first paint is already "My feed". A hint that
 *   turns out wrong falls through to the global feed below with no extra request: it was loaded
 *   all along.
 * - **anything else** — anonymous, or signed in with an unverified address, which can follow
 *   nothing. The global feed, rendered exactly as `/feed` renders it.
 *
 * That second branch used to carry an extra panel: a "Sign in to see a timeline" line for
 * anonymous visitors, and a "Your timeline is not open yet" panel for signed-in ones. Both are
 * gone (NEU-1410), and nothing replaced them: sign-in and *Subscribe* live in the header's
 * account menu, and the global feed does not promote the subscription (NEU-1409 was cancelled).
 * The one offer on this page is the banner above a free account's own feed (`FreeAccountBanner`,
 * FT-25).
 *
 * What is left is worth stating plainly: for a reader without a timeline, `/` and `/feed`
 * render the same thing. `GlobalFeed` owns its own heading so they cannot drift.
 */
export function TimelineOrFeed({ feed }: { feed: FeedDayResponse }) {
  const access = useFollowAccess();

  if (access === "anonymous" || access === "unverified") return <GlobalFeed feed={feed} />;
  return <TimelinePage />;
}
