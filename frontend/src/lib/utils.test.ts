import { describe, expect, it } from "vitest";
import { cn } from "./utils";

describe("cn", () => {
  it("keeps the update text size beside a text colour (NEU-3088)", () => {
    expect(cn("text-update", "text-foreground").split(" ")).toEqual([
      "text-update",
      "text-foreground",
    ]);
  });

  it("lets a later size replace the update size", () => {
    expect(cn("text-update", "text-xs")).toBe("text-xs");
  });
});
