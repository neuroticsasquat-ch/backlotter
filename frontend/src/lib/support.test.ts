import { describe, expect, it } from "vitest";
import privacyMd from "@/content/legal/privacy.md?raw";
import termsMd from "@/content/legal/terms.md?raw";
import { PRIVACY_EMAIL, SUPPORT_EMAIL } from "@/lib/support";

/** Every address of ours a document names, once each. */
const addressesIn = (md: string) => [...new Set(md.match(/[\w.+-]+@backlotter\.com/g))];

// The legal pages are Markdown, so they repeat the addresses: this keeps the copies the same.
describe("the addresses the legal pages give", () => {
  it("is the support address in the terms", () => {
    expect(addressesIn(termsMd)).toEqual([SUPPORT_EMAIL]);
  });

  it("is the privacy address alone in the privacy policy", () => {
    expect(addressesIn(privacyMd)).toEqual([PRIVACY_EMAIL]);
  });
});
