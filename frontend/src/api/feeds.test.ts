import { describe, expect, it } from "vitest";
import { ApiError } from "./client";
import { feedFormErrors } from "./feeds";

describe("feedFormErrors", () => {
  it("puts a failed check's reason on the URL field", () => {
    const err = new ApiError(422, "Request failed with status 422", {
      detail: { code: "feed_check_failed", reason: "timed out" },
    });
    expect(feedFormErrors(err)).toEqual({ url: "timed out" });
  });

  it.each([
    ["feed_name_taken", { name: "Another feed already has this name." }],
    ["feed_url_taken", { url: "Another feed already has this URL." }],
    ["feed_url_invalid", { url: "Use a public https URL." }],
    ["feed_not_found", { form: "This feed no longer exists. Reload the page." }],
  ])("maps %s to its field", (code, expected) => {
    expect(feedFormErrors(new ApiError(409, code, { detail: code }))).toEqual(expected);
  });

  it("puts anything else on the form", () => {
    const err = new ApiError(422, "Request failed with status 422", { detail: [{ msg: "x" }] });
    expect(feedFormErrors(err)).toEqual({ form: "Request failed with status 422" });
    expect(feedFormErrors(new Error("offline"))).toEqual({ form: "offline" });
  });
});
