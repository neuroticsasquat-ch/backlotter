import { describe, expect, it } from "vitest";

import { ApiError } from "@/api/client";
import { detailOf, retryHint } from "./api-errors";

const err = (body: unknown) => new ApiError(429, "x", body);

describe("detailOf", () => {
  it("reads a string detail", () => {
    expect(detailOf(err({ detail: "waitlist_closed" }))).toBe("waitlist_closed");
  });

  it("is null for a body without one", () => {
    expect(detailOf(err(null))).toBeNull();
    expect(detailOf(err({ detail: [{ msg: "bad" }] }))).toBeNull();
  });
});

describe("retryHint", () => {
  it("says seconds under a minute, singular and plural", () => {
    expect(retryHint(err({ retry_after: 1 }))).toBe("in 1 second");
    expect(retryHint(err({ retry_after: 30 }))).toBe("in 30 seconds");
  });

  it("rounds a minute or more up to whole minutes", () => {
    expect(retryHint(err({ retry_after: 60 }))).toBe("in 1 minute");
    expect(retryHint(err({ retry_after: 61 }))).toBe("in 2 minutes");
  });

  it("falls back when the body has no number", () => {
    expect(retryHint(err({}))).toBe("in a little while");
  });
});
