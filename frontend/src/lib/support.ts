/**
 * The addresses the site gives people to write to. Constants and not an API value, because the
 * support page is what somebody opens when something is broken.
 *
 * The backend's `SUPPORT_EMAIL` setting must carry the same support address: it is the billing
 * mails' reply-to, and the renewal notice names it. The legal pages repeat both addresses, and
 * `support.test.ts` holds them to these.
 */
export const SUPPORT_EMAIL = "support@backlotter.com";

/** For requests about personal data only. */
export const PRIVACY_EMAIL = "privacy@backlotter.com";
