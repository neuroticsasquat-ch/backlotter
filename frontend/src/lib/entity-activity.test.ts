import { describe, expect, it } from "vitest";
import { makeEvent } from "@/test/msw/entity-events";
import { isNewsBacked } from "@/lib/entity-activity";

describe("isNewsBacked", () => {
  it("reads the story flag, whatever the card's provenance", () => {
    // A TMDB-carded beat a trade covered afterwards keeps `provenance: "catalog"` for ever,
    // and a story-born card can lose its only story (CONTEXT.md **News-backed**).
    expect(isNewsBacked(makeEvent({ provenance: "catalog", news_backed: true }))).toBe(true);
    expect(isNewsBacked(makeEvent({ provenance: "story", news_backed: false }))).toBe(false);
  });

  it("falls back to provenance for a card with no flag", () => {
    // An API older than NEU-3051, for the minutes between the two deploys.
    expect(isNewsBacked(makeEvent({ provenance: "story", news_backed: undefined }))).toBe(true);
    expect(isNewsBacked(makeEvent({ provenance: "catalog", news_backed: undefined }))).toBe(false);
  });
});
