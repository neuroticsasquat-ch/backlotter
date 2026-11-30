import { describe, expect, it } from "vitest";
import { describeUserAgent } from "./user-agent";

/** Real headers, as current releases send them. */
const UA = {
  chromeMac:
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
  firefoxWindows:
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0",
  firefoxLinux: "Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0",
  safariMac:
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Safari/605.1.15",
  edgeWindows:
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0",
  safariIphone:
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1",
  chromeIphone:
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) CriOS/131.0.6778.73 Mobile/15E148 Safari/604.1",
  chromeAndroid:
    "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36",
  chromeChromebook:
    "Mozilla/5.0 (X11; CrOS x86_64 14541.0.0) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
};

describe("describeUserAgent (AM-8)", () => {
  it.each([
    ["desktop Chrome", UA.chromeMac, "Chrome on macOS"],
    ["desktop Firefox", UA.firefoxWindows, "Firefox on Windows"],
    ["desktop Safari", UA.safariMac, "Safari on macOS"],
    // Edge also says `Chrome/` and `Safari/`, so this is the ordering case.
    ["desktop Edge", UA.edgeWindows, "Edge on Windows"],
    // An iPhone says "like Mac OS X": iOS must win over macOS.
    ["iOS Safari", UA.safariIphone, "Safari on iOS"],
    ["Android Chrome", UA.chromeAndroid, "Chrome on Android"],
    ["Chrome on iOS, which names itself CriOS", UA.chromeIphone, "Chrome on iOS"],
    ["Firefox on Linux", UA.firefoxLinux, "Firefox on Linux"],
    ["Chrome on a Chromebook", UA.chromeChromebook, "Chrome on ChromeOS"],
  ])("names %s", (_, ua, label) => {
    expect(describeUserAgent(ua)).toBe(label);
  });

  it("leaves versions out of the label", () => {
    expect(describeUserAgent(UA.chromeMac)).not.toMatch(/\d/);
  });

  it.each([
    ["null", null],
    ["an empty string", ""],
    ["an unrecognised string", "curl/8.4.0"],
    ["a web view that names no browser", "Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X)"],
  ])("is 'Unknown browser' for %s", (_, ua) => {
    expect(describeUserAgent(ua)).toBe("Unknown browser");
  });

  it("names the browser alone when the system is not one it knows", () => {
    expect(describeUserAgent("Mozilla/5.0 (Haiku) Gecko/20100101 Firefox/133.0")).toBe("Firefox");
  });
});
