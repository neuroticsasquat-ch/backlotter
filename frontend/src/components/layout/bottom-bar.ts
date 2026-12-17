import { createContext, use } from "react";

/**
 * Where the **bottom bar** shows (NEU-3079, D-5), the one place that says so. Two things ask: the
 * layout, which renders the bar, and the header's menu, which leaves out the nav links where the
 * bar already has them (D-2).
 *
 * - Every page under the public layout, its error and busy pages included.
 * - The reader's own Follows, Import and Settings, under `/me/`.
 * - Nowhere else: not sign-in, signup or the other account forms, whose bar would offer ways out
 *   of a form being filled in, and not the admin pages.
 *
 * Phones only: the bar and the menu are both hidden from `md` up, so this answers "would a phone
 * show it here", not "is it on screen".
 */
export function bottomBarShows(layout: "public" | "spa", pathname: string): boolean {
  return layout === "public" || pathname.startsWith("/me/");
}

/** The layout's answer from {@link bottomBarShows}, for the header's menu, which both layouts
 *  share and which cannot tell which one it is in. False outside a layout. */
export const BottomBarContext = createContext(false);

export function useBottomBarShows(): boolean {
  return use(BottomBarContext);
}
