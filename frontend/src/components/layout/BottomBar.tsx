import { useFollowAccess } from "@/components/follow/access";
import { NavItemLink } from "@/components/layout/NavItemLink";
import { navItemsFor } from "@/components/layout/nav-items";
import { MobileSearch } from "@/components/search/MobileSearch";

const ITEM =
  "flex h-full w-full flex-col items-center justify-center gap-1 text-xs transition-colors";

/**
 * The **bottom bar**: the reader's main pages, then Search, fixed to the bottom of a phone's
 * screen (NEU-3079, D-1). Hidden from `md` up, where the same pages are in the header. Which
 * layouts render it is {@link bottomBarShows}.
 *
 * The pages are `navItemsFor`, the wide nav's list, so it reads `useFollowAccess` as the wide
 * nav does: the server render and the first client paint agree, with the timeline hint and
 * without it.
 *
 * Named "Mobile navigation", the name the header's menu gives its nav links. The two never share
 * a page: where the bar shows, the menu leaves them out.
 *
 * Its height is `--bottom-bar-height` (`globals.css`), which also sizes the space below the
 * footer, the toast offset and `scroll-padding-bottom`. The `bottom-bar` class is what those
 * rules look for, and what hides the bar while a text field on the page has focus (D-7).
 */
export function BottomBar() {
  const access = useFollowAccess();
  return (
    <nav
      aria-label="Mobile navigation"
      className="bottom-bar fixed inset-x-0 bottom-0 z-40 border-t border-border bg-background pb-[env(safe-area-inset-bottom)] pl-[env(safe-area-inset-left)] pr-[env(safe-area-inset-right)] md:hidden"
    >
      <ul className="flex h-(--bottom-bar-height)">
        {navItemsFor(access).map((item) => (
          <li key={item.href} className="flex-1">
            <NavItemLink
              item={item}
              className={({ isActive }) =>
                isActive
                  ? `${ITEM} font-semibold text-foreground`
                  : `${ITEM} text-muted-foreground hover:text-foreground`
              }
            >
              <item.icon aria-hidden="true" className="h-5 w-5" />
              <span>{item.label}</span>
            </NavItemLink>
          </li>
        ))}
        <li className="flex-1">
          <MobileSearch className={`${ITEM} text-muted-foreground hover:text-foreground`} />
        </li>
      </ul>
    </nav>
  );
}
