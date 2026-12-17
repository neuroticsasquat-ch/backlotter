import { useEffect, useRef } from "react";
import { useLocation } from "react-router";
import { useFollowAccess } from "@/components/follow/access";
import { NavItemLink } from "@/components/layout/NavItemLink";
import { navItemsFor } from "@/components/layout/nav-items";
import { useBottomBarShows } from "@/components/layout/bottom-bar";
import HeaderAccount from "@/components/layout/HeaderAccount";

/**
 * Collapsed navigation menu (all viewports): a <details> disclosure holding the nav
 * links plus the account island (Log in / account). Where the bottom bar shows, the bar has
 * the nav links, so the menu holds the account links alone (NEU-3079, D-2); a page without the
 * bar (sign-in, the account forms, admin) keeps them here. Native <details> keeps it usable
 * without JS; a small client enhancement closes it on outside-click and on navigation
 * (so it never lingers open over a new page or after clicking elsewhere).
 */
export function NavMenu() {
  const ref = useRef<HTMLDetailsElement>(null);
  const location = useLocation();
  const access = useFollowAccess();
  const barShows = useBottomBarShows();

  // Close when the route changes — e.g. picking a menu link loads a new page.
  useEffect(() => {
    if (ref.current) ref.current.open = false;
  }, [location.key]);

  // Close when the user presses anywhere outside the menu.
  useEffect(() => {
    function onPointerDown(e: MouseEvent) {
      const el = ref.current;
      if (el?.open && !el.contains(e.target as Node)) el.open = false;
    }
    document.addEventListener("pointerdown", onPointerDown);
    return () => document.removeEventListener("pointerdown", onPointerDown);
  }, []);

  // The button and every row are 44 pixels tall (NEU-3088 D-7): the menu shows below `md` only.
  // The wordmark beside the button is taller, so the header does not grow.
  const linkClass = ({ isActive }: { isActive: boolean }) =>
    isActive
      ? "block rounded px-3 py-3 text-sm font-medium hover:bg-muted"
      : "block rounded px-3 py-3 text-sm text-muted-foreground hover:bg-muted hover:text-foreground";

  return (
    <details ref={ref} className="relative md:hidden">
      <summary
        aria-label="Open menu"
        className="flex h-11 w-11 cursor-pointer list-none items-center justify-center rounded-md text-foreground hover:bg-muted [&::-webkit-details-marker]:hidden"
      >
        <svg
          aria-hidden="true"
          viewBox="0 0 24 24"
          className="h-5 w-5"
          fill="none"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
        >
          <line x1="4" y1="7" x2="20" y2="7" />
          <line x1="4" y1="12" x2="20" y2="12" />
          <line x1="4" y1="17" x2="20" y2="17" />
        </svg>
      </summary>
      <div className="absolute right-0 top-full z-50 mt-2 w-48 rounded-md border border-border bg-background p-1 shadow-lg">
        {!barShows && (
          <nav aria-label="Mobile navigation">
            <ul className="flex flex-col">
              {navItemsFor(access).map((item) => (
                <li key={item.href}>
                  <NavItemLink item={item} className={linkClass} />
                </li>
              ))}
            </ul>
          </nav>
        )}
        {/* The account island draws the line that separates it from the nav links above, and
            only when there are any. */}
        <HeaderAccount separated={!barShows} />
      </div>
    </details>
  );
}
