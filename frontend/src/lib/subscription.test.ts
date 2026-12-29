import { describe, expect, it } from "vitest";
import { makeAuthedUser, makeSubscription } from "@/test/msw/me";
import { billingDate, firstChargeDate, isSubscriber } from "./subscription";

describe("firstChargeDate", () => {
  it("is 14 days on, across a year's end", () => {
    expect(firstChargeDate(new Date("2026-12-28T17:00:00Z"), "UTC")).toBe("January 11");
  });

  it("is the buyer's calendar day, not UTC's", () => {
    // 7 pm on December 28 in Los Angeles: the charge lands on the evening of January 11 there.
    const evening = new Date("2026-12-29T03:00:00Z");
    expect(firstChargeDate(evening, "America/Los_Angeles")).toBe("January 11");
    expect(firstChargeDate(evening, "UTC")).toBe("January 12");
  });
});

describe("billingDate", () => {
  it("is the subscriber's calendar day, not UTC's", () => {
    const evening = "2027-01-12T03:00:00Z";
    expect(billingDate(evening, "America/Los_Angeles")).toBe("Jan 11, 2027");
    expect(billingDate(evening, "UTC")).toBe("Jan 12, 2027");
  });
});

describe("isSubscriber", () => {
  const withStatus = (status: string) =>
    makeAuthedUser({ subscription: makeSubscription({ status }) });

  it.each(["trialing", "active", "past_due", "unpaid", "paused"])(
    "counts a subscription that is %s",
    (status) => expect(isSubscriber(withStatus(status))).toBe(true),
  );

  it.each(["canceled", "incomplete_expired"])("does not count one that is %s", (status) =>
    expect(isSubscriber(withStatus(status))).toBe(false),
  );

  it("does not count a visitor, or an account with access and no subscription", () => {
    expect(isSubscriber(null)).toBe(false);
    expect(isSubscriber(makeAuthedUser({ entitled: true }))).toBe(false);
  });
});
