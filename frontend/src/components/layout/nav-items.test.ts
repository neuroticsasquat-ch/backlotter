import { describe, expect, it } from "vitest";
import type { FollowAccess } from "@/components/follow/access";
import { isNavItemCurrent, navItemsFor } from "@/components/layout/nav-items";

const calendarItem = (access: FollowAccess) =>
  navItemsFor(access).find((item) => item.label === "Calendar");

describe("navItemsFor — the Calendar item (NEU-1544, D-1544.1)", () => {
  // `/calendar` is All releases for everyone, so a reader with films of their own is sent to
  // the address that opens on them; a hint that turns out wrong is replaced onto `/calendar`.
  it.each(["free", "ready", "hinted"] as const)(
    "sends a %s reader to their own films",
    (access) => {
      expect(calendarItem(access)).toMatchObject({
        label: "Calendar",
        href: "/calendar/my-films",
        activePath: "/calendar",
      });
    },
  );

  it.each(["anonymous", "unverified"] as const)("sends a %s reader to /calendar", (access) => {
    expect(calendarItem(access)?.href).toBe("/calendar");
  });
});

/** The labels of the items current at `pathname`. */
const currentAt = (access: FollowAccess, pathname: string) =>
  navItemsFor(access)
    .filter((item) => isNavItemCurrent(item, pathname))
    .map((item) => item.label);

const CALENDAR_ADDRESSES = [
  "/calendar",
  "/calendar/at-home",
  "/calendar/my-films",
  "/calendar/my-films/at-home",
];

describe("isNavItemCurrent (NEU-3079, D-6)", () => {
  describe.each(["anonymous", "unverified"] as const)("for a %s reader", (access) => {
    // `/` and `/feed` show this reader the same page, so it is Updates on both.
    it.each(["/", "/feed"])("marks Updates on %s", (pathname) => {
      expect(currentAt(access, pathname)).toEqual(["Updates"]);
    });

    it.each(CALENDAR_ADDRESSES)("marks Calendar on %s", (pathname) => {
      expect(currentAt(access, pathname)).toEqual(["Calendar"]);
    });

    it("marks nothing on a film page or below /feed", () => {
      expect(currentAt(access, "/film/the-odyssey-2026")).toEqual([]);
      expect(currentAt(access, "/feed/anything")).toEqual([]);
    });
  });

  describe.each(["hinted", "free", "ready"] as const)("for a %s reader", (access) => {
    // For this reader `/` and `/feed` are different pages, so each marks only its own.
    it("marks My feed on / and All updates alone on /feed", () => {
      expect(currentAt(access, "/")).toEqual(["My feed"]);
      expect(currentAt(access, "/feed")).toEqual(["All updates"]);
    });

    it.each(CALENDAR_ADDRESSES)("marks Calendar on %s", (pathname) => {
      expect(currentAt(access, pathname)).toEqual(["Calendar"]);
    });

    it("marks nothing on a film page", () => {
      expect(currentAt(access, "/film/the-odyssey-2026")).toEqual([]);
    });
  });
});
