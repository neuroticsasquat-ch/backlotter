import type { ReactNode } from "react";
import { Link, useLocation } from "react-router";
import { isNavItemCurrent, type NavItem } from "@/components/layout/nav-items";

/** One primary-nav item, for the inline nav, the menu and the bottom bar. `children` replaces
 *  the label as the link's content, for the bar's icon over its label. */
export function NavItemLink({
  item,
  className,
  children,
}: {
  item: NavItem;
  className: (state: { isActive: boolean }) => string;
  children?: ReactNode;
}) {
  const { pathname } = useLocation();
  const isActive = isNavItemCurrent(item, pathname);
  return (
    <Link
      to={item.href}
      aria-current={isActive ? "page" : undefined}
      className={className({ isActive })}
    >
      {children ?? item.label}
    </Link>
  );
}
