import { useEffect, useRef } from "react";
import { useLocation } from "react-router";
import type { Fold } from "./use-fold";

/** The element id a URL hash names, or null. A hash that is not valid percent-encoding names
 *  nothing, rather than throwing out of the effect and taking the page down with it. */
function anchorOf(hash: string): string | null {
  try {
    return decodeURIComponent(hash.slice(1)) || null;
  } catch {
    return null;
  }
}

/** **A link to one row opens the fold** (NEU-3071 D-8, NEU-3070 D-8). Any hash that names a
 *  folded row opens the list, then scrolls to it: on a first load, on a move from another page,
 *  and from a link on this one. `indexOf` says where in page order the row a hash names sits, or
 *  `undefined` when it is not on the page.
 *
 *  The fold is never worked out from the hash during render: the server never sees the hash, so
 *  the first paint would not match it (UX-5). And React Router's own scroll to the hash cannot
 *  reach a hidden row, so the scroll is done here, once the row is shown. It runs on every
 *  navigation, not only when the hash changes, so the same link followed again after "Show
 *  fewer" opens the list again. A hash for a row that is shown, or that is not on the page,
 *  leaves the fold alone. */
export function useUnfoldToHash(
  fold: Pick<Fold, "open" | "setOpen" | "beyondFold">,
  indexOf: (anchor: string) => number | undefined,
): void {
  const location = useLocation();
  // The row to land on once the fold has opened and the row is shown.
  const scrollTo = useRef<string | null>(null);
  const { beyondFold, open, setOpen } = fold;

  // `location` is the trigger: each navigation is a new object, the same hash included.
  useEffect(() => {
    const anchor = anchorOf(location.hash);
    if (!anchor || open) return;
    const index = indexOf(anchor);
    if (index === undefined || !beyondFold(index)) return;
    scrollTo.current = anchor;
    // eslint-disable-next-line react-hooks/set-state-in-effect -- syncing the fold to the URL's hash, which only the browser knows
    setOpen(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- runs per navigation; the rest is read as it stands then
  }, [location]);

  useEffect(() => {
    if (!open || !scrollTo.current) return;
    document.getElementById(scrollTo.current)?.scrollIntoView();
    scrollTo.current = null;
  }, [open]);
}
