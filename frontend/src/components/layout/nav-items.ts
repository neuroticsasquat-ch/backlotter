import { CalendarDays, House, Newspaper, type LucideIcon } from "lucide-react";
import { matchPath } from "react-router";
import type { FollowAccess } from "@/components/follow/access";
import { DEFAULT_CALENDAR_ADDRESS, calendarPath } from "@/lib/calendar";
import { SITE_NAME } from "@/lib/seo";

export const WORDMARK = SITE_NAME;

export interface NavItem {
  label: string;
  href: string;
  /** The path whose whole subtree lights the item, when that is wider than `href`'s: the Calendar
   *  item links to one of the four calendar addresses but is the current page on all of them
   *  (NEU-1544). Defaults to `href`. */
  activePath?: string;
  /** One more path the item is current on, matched exactly: Updates for a reader without a
   *  timeline, on `/feed`, which shows them the same page as `/` (NEU-3079, D-6). Not folded into
   *  `href` or `activePath`, because for a reader with a timeline `/` and `/feed` are different
   *  pages and only one may be marked. */
  alsoCurrentOn?: string;
  /** The bottom bar's picture for the item, over its label (NEU-3079, D-1). The wide nav and the
   *  menu show the label alone. */
  icon: LucideIcon;
}

/**
 * The primary nav, which depends on whether the reader has a timeline to be offered.
 *
 * `/` is the reader's own timeline once they are signed in **with a verified address**
 * (NEU-1354, D-12, ADR-0039), and the global feed otherwise — which is exactly what `/feed`
 * renders. So for anyone else the two items were the *same destination under two names*,
 * and the second one is dropped.
 *
 * The predicate is `access`, not "is signed in": an `unverified` account sees the global feed on
 * `/` just as an anonymous visitor does, so it gets the same single item.
 * That is the same split `useFollowAccess` already drives for the follow buttons
 * and `TimelineOrFeed`, which is why this takes it rather than inventing its own.
 *
 * The labels for a reader who *does* have both say which feed is which. "Updates" and "All
 * updates" did not: nothing in the pair conveyed that the first was narrowed to the people
 * you follow and the second was everything we track.
 *
 * **Each label is the name of the page it leads to**, not a separate word for it. "All
 * updates" is what `/feed` already calls itself in its heading and its `<title>`; "My feed"
 * is what `/` is renamed to. A nav that says one thing and lands on a page headed another
 * makes the reader check whether they arrived.
 *
 * `hinted` gets the two-item form too: the timeline hint predicts `free` or `ready`, and the
 * home page is already showing the "My feed" skeleton for it (NEU-1468, D-1468.5). A hint that
 * turns out wrong collapses the nav with the page when `/me` answers.
 *
 * The Calendar item is the same label for everyone but not the same address: `/calendar` is All
 * releases whoever is looking (NEU-1544, D-1544.1), so a reader with films of their own is sent
 * to `/calendar/my-films`, where the calendar opens on them. A `hinted` reader goes there too;
 * if the hint is wrong, the page replaces itself onto `/calendar` once `/me` answers (D-1544.2).
 */
export function navItemsFor(access: FollowAccess): NavItem[] {
  if (access !== "anonymous" && access !== "unverified") {
    return [
      { label: "My feed", href: "/", icon: House },
      { label: "All updates", href: "/feed", icon: Newspaper },
      {
        label: "Calendar",
        href: calendarPath({ tab: "films", kind: "theatrical" }),
        activePath: calendarPath(DEFAULT_CALENDAR_ADDRESS),
        icon: CalendarDays,
      },
    ];
  }
  // `/feed` keeps working and stays in the sitemap; it is just not worth a nav entry when it
  // is a second door onto the page the reader is already looking at. A reader who arrives there
  // anyway is on Updates, so that item is marked there too.
  return [
    { label: "Updates", href: "/", alsoCurrentOn: "/feed", icon: Newspaper },
    { label: "Calendar", href: calendarPath(DEFAULT_CALENDAR_ADDRESS), icon: CalendarDays },
  ];
}

/** Whether `item` is the page at `pathname`. A `NavLink` would light only on `href`'s own
 *  subtree, and the Calendar item for a reader with a timeline links to
 *  `/calendar/my-films` while being the current page on `/calendar` too (NEU-1544), so this matches
 *  `activePath` instead. `/` lights on itself alone, as `end` did on the `NavLink`, and `alsoCurrentOn` on itself alone
 *  (NEU-3079, D-6). */
export function isNavItemCurrent(item: NavItem, pathname: string): boolean {
  if (matchPath({ path: item.activePath ?? item.href, end: item.href === "/" }, pathname)) {
    return true;
  }
  return item.alsoCurrentOn !== undefined && matchPath(item.alsoCurrentOn, pathname) !== null;
}
