import { describe, expect, it } from "vitest";
import { safeNext, withNext } from "./safe-next";

describe("safeNext (FT-19)", () => {
  it.each(["/", "/film/x", "/subscribe?plan=annual", "/film/x?a=1#news", "/film/amélie-🎬"])(
    "keeps %j, a path on this site",
    (value) => {
      expect(safeNext(value)).toBe(value);
    },
  );

  it.each([
    ["nothing", null],
    ["an empty string", ""],
    ["another host", "//evil.example"],
    ["a URL", "https://evil.example"],
    ["a backslash, which a browser reads as a slash", "/\\evil"],
    ["a script", "javascript:alert(1)"],
    ["a relative path", "film/x"],
    ["a double slash further in, which `/.` can bring to the front", "/.//evil.example"],
    ["a tab, which a browser strips", "/\t/evil.example"],
    ["a newline", "/film/x\n"],
    ["a C1 control character", "/film/\u0085x"],
    ["a lone surrogate", "/film/\ud800"],
    ["more than 2048 characters", `/${"a".repeat(2048)}`],
  ])("drops %s", (_, value) => {
    expect(safeNext(value)).toBeNull();
  });

  it("keeps exactly 2048 characters", () => {
    const value = `/${"a".repeat(2047)}`;
    expect(safeNext(value)).toBe(value);
  });
});

describe("withNext", () => {
  it("carries the return address, encoded", () => {
    expect(withNext("/login", "/subscribe?plan=annual")).toBe(
      "/login?next=%2Fsubscribe%3Fplan%3Dannual",
    );
  });

  it("leaves the path alone when there is none", () => {
    expect(withNext("/login", null)).toBe("/login");
  });
});
