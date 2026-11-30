/**
 * The name the sessions list gives a browser (AM-8): browser family and OS family from a raw
 * `User-Agent`, such as "Chrome on macOS", with no versions. The API returns the header as the
 * browser sent it, and this is the only place that reads it.
 *
 * Hand-rolled rather than a parsing library: the label is all this one section shows, and the
 * handful of families below covers what signs in here. Anything else, a null header included,
 * is "Unknown browser"; the raw string is still the row's `title`, so nothing is hidden.
 */
export const UNKNOWN_BROWSER = "Unknown browser";

/** Checked in order, so a browser built on another one comes before it: every Chromium
 *  browser also says `Chrome/`, and every browser on iOS and most on Android say `Safari/`.
 *  The iOS tokens (`CriOS`, `FxiOS`, `EdgiOS`) are how other browsers name themselves there,
 *  where they all run on WebKit. */
const BROWSERS: ReadonlyArray<readonly [name: string, pattern: RegExp]> = [
  ["Edge", /\b(?:Edg|EdgA|EdgiOS)\//],
  ["Opera", /\b(?:OPR|OPiOS)\//],
  ["Samsung Internet", /\bSamsungBrowser\//],
  ["Firefox", /\b(?:Firefox|FxiOS)\//],
  ["Chrome", /\b(?:Chrome|CriOS)\//],
  // Safari is what is left that says both `Version/` and `Safari/`: an in-app web view on iOS
  // drops one of them, and naming it "Safari" would be a guess.
  ["Safari", /\bVersion\/.*\bSafari\//],
];

/** iOS and Android before macOS and Linux: an iPhone says "like Mac OS X", and Android is
 *  Linux underneath and says so. An iPad asking for the desktop site reports itself as a Mac,
 *  and is named as one. */
const SYSTEMS: ReadonlyArray<readonly [name: string, pattern: RegExp]> = [
  ["iOS", /\b(?:iPhone|iPad|iPod)\b/],
  ["Android", /\bAndroid\b/],
  ["Windows", /\bWindows\b/],
  ["ChromeOS", /\bCrOS\b/],
  ["macOS", /\bMac OS X\b|\bMacintosh\b/],
  ["Linux", /\bLinux\b/],
];

const match = (ua: string, table: typeof BROWSERS) =>
  table.find(([, pattern]) => pattern.test(ua))?.[0] ?? null;

export function describeUserAgent(ua: string | null | undefined): string {
  if (!ua) return UNKNOWN_BROWSER;
  const browser = match(ua, BROWSERS);
  if (!browser) return UNKNOWN_BROWSER;
  const system = match(ua, SYSTEMS);
  return system ? `${browser} on ${system}` : browser;
}
