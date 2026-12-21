import { describe, expect, it } from "vitest";
import { FOLD_LIMIT, foldShown } from "@/lib/fold";

describe("foldShown", () => {
  it.each([
    [0, 0],
    [5, 5],
    [7, 7], // would hide two: not worth a button
    [8, 5], // hides three: folds
    [9, 5],
    [64, 5],
  ])("shows %i rows as %i at the default limit", (total, shown) => {
    expect(foldShown(total)).toBe(shown);
  });

  it("defaults to five rows", () => {
    expect(FOLD_LIMIT).toBe(5);
  });

  it("takes another limit, keeping the minimum of three hidden", () => {
    expect(foldShown(5, 3)).toBe(5);
    expect(foldShown(6, 3)).toBe(3);
  });
});
