# NEU-3406 — `/support` page, `SUPPORT_EMAIL`, and a 404 route

**Ticket:** NEU-3406 · **Story:** NEU-3400 · **Project spec:**
`bl-subscription-and-billing-project-spec.md` (SB-19; M4; §7 the mistyped address) ·
**Blocks:** NEU-3418 · **Blocked by:** nothing · **ADR:** none added

Written by `/personal:planit NEU-3406` on 2026-12-30, from an interview with Tom. Where this
file and the ticket differ, this file governs. They differ in three places: `SUPPORT_EMAIL`
already exists (NEU-3414 added it), so what is left of it here is a boot check and the
production value (D-6, D-7); `/subscribe/done` also links the page (D-4); and the mailbox test is
stricter than "one test message" (D-8).

## Problem

A paying customer has no page that says how to reach anyone. An unknown URL answers 404 already,
but as the root `ErrorBoundary`: a bare "404 Not Found" with no header, nav or footer.

**Evidence.** `frontend/src/routes.ts` has no `support` route and no catch-all.
`frontend/src/root.tsx:54` is what an unknown path renders. `validate_billing_configuration`
(`src/upmovies/billing/gateway.py:52`) checks four Stripe settings and not `SUPPORT_EMAIL`, which
the renewal notice refuses to send without (`billing/billing_mail.py:81`).

## What is already built

- `SUPPORT_EMAIL` (`config.py:872`), in `a@b.co` or `Name <a@b.co>` form, refused at boot if set
  without an `@`. It is the reply-to of the five billing mails (`billing_mail.deliver`), and the
  renewal notice names it. Both compose files pass it through. It is unset in production.
- `frontend/src/content/legal/terms.md` names `support@backlotter.com` twice, as it has since
  2026-06-30. `privacy.md` names `privacy@backlotter.com` and must not name the support one.
- Mail for `backlotter.com` goes to Google Workspace (MX records read 2026-12-30).
- The public layout's loader makes no API call, so a route in it with no loader of its own
  renders while the API is down.
- `handleError` (`entry.server.tsx`) reports no route error response, and the root boundary
  reports none under 500.

## Decisions

**D-1. The support address is `support@backlotter.com`,** an alias or group in Google Workspace
that delivers to the inbox Tom reads daily. Not a mailbox of its own: that is one more inbox to
remember. The terms already name it, so NEU-3405's D-10 is settled with no change to them.

**D-2. The frontend gets the address from a constant,** `SUPPORT_EMAIL` in a new
`frontend/src/lib/support.ts`, with `PRIVACY_EMAIL` beside it. `/support` is the first thing a
person opens when something is broken, so it must not need the API. A test pins the terms' and
the privacy policy's addresses to the two constants, so the copies cannot drift. The backend's
`SUPPORT_EMAIL` must carry the same address; D-7 sets it and `AGENTS.md` says so.

**D-3. `/support` is a static public route** in the public layout: no loader, server-rendered,
`meta` from `buildMeta` (title `Support`). Its copy, approved in the interview and used verbatim:

> # Support
>
> Write to [support@backlotter.com](mailto:support@backlotter.com) and a person will answer.
> Please write from the address your account uses, so we can find it.
>
> **Cancelling a subscription.** Open [Settings](/me/settings) and choose Manage subscription.
> If you can't sign in, write to us and we will cancel it for you.
>
> **Can't sign in.** [Ask for a new password link](/forgot). If the email doesn't arrive, write
> to us.
>
> **Paid but got no email.** Check your spam folder. If it isn't there, the address typed at
> checkout may be wrong: write to us with the address you meant to use and the date you paid.
>
> **Your data.** Requests about your personal data go to
> [privacy@backlotter.com](mailto:privacy@backlotter.com). See the [privacy policy](/privacy).

No promised reply time. The four bold items may be headings or a list; the words are fixed.

**D-4. Where it is linked.**

- The footer, as a third link, `Support`, beside Terms and Privacy. The nav's `aria-label`
  changes from `Legal` to `Footer`, since Support is not a legal page.
- `/subscribe`, one line under the bullet list: "Questions before you buy? See
  [Support](/support)."
- `/subscribe/done`, in the signed-out "Check your email" panel and in the "still being
  confirmed" state: "Nothing arrived, or something looks wrong? [Get help](/support)."
- Each of the five billing mails (`set_password`, `subscription_active`,
  `subscription_duplicate`, `subscription_us_only`, `subscription_renewal`), text and HTML: a
  line before the sign-off, "Questions? Reply to this email, or see {{ support_url }}." The
  renewal notice keeps naming the address, which SB-23 requires: its line becomes "Questions?
  Write to {{ support_email }}, or see {{ support_url }}." `support_url` is
  `{PUBLIC_BASE_URL}/support`, in every billing mail's context.

The two site lines and the mail line are this file's wording, not the interview's.

**D-5. The 404 page is a catch-all route, `*`, last in the public layout,** so it has the
header, nav, search and footer. It shows "Page not found", "There is nothing at this address."
and a *Back to home* link: `/subscribe`'s 404 wording, moved to one shared component
(`components/NotFoundPage.tsx`) that `SubscribeErrorBoundary` also renders. Its loader **returns**
`data(null, { status: 404 })` and the route's component renders the page. Nothing is thrown, so
`handleError` and every `ErrorBoundary` stay out of it and nothing can be reported. If React
Router 8 does not put a returned status on the document, throw the response and render the same
component from the route's `ErrorBoundary`; either way criterion 4 decides. Its `meta` is a title
only, with no canonical link and no `og:url`. Film, person, studio, franchise and calendar keep
their own not-found wording. The root boundary keeps its 404 branch for what the catch-all does
not serve (a non-`GET` to an unknown path is
React Router's 405, which the root boundary also renders).

**D-6. Boot refuses `BILLING_ENABLED=true` with `SUPPORT_EMAIL` empty.**
`validate_billing_configuration` names it beside the four Stripe settings. The API and the
`purge` job both run that check, so the deploy that turns billing on fails at once and names it.
The check does not cover `BILLING_ENABLED=false` with a Stripe key set, which is NEU-3418's
test-clock run: there the renewal notice's own refusal still stands, and D-7 has set the value.

**D-7. This ticket sets the production value,** `SUPPORT_EMAIL=Backlotter <support@backlotter.com>`,
on `backlotter-api` and `backlotter-worker`. It is safe with billing off. NEU-3418's runbook then
confirms it instead of setting it.

**D-8. The mailbox is proven from outside and back.** One message from an address outside the
Workspace reaches the inbox, and a reply to it arrives from `support@backlotter.com`. A group can
refuse outside senders, so a test from inside would pass while a customer's mail bounced.

## Rejected

- **A contact form** (the ticket's). It needs spam handling and a delivery path.
- **The address from the API** (`support_email` on `GET /auth/signup-policy`). One source, but
  the support page then fails whenever the API is down or the setting is unset.
- **A build or Worker variable.** A second place to set a value the terms hard-code anyway.
- **A mailbox of its own, or another address.** See D-1.
- **A promised reply time.** One person has to keep it.
- **Onward links or a search box on the 404 page.** The header and footer already hold them.
- **Linking `/support` from the terms.** Their wording was settled on 2026-12-30 and the address
  in them is right.
- **Leaving `SUPPORT_EMAIL` to the launch runbook alone.** A miss would show weeks later, as a
  failed purge run when the first renewal notice came due.

## Changes

Frontend:

- `src/lib/support.ts` (new): the two constants.
- `src/routes/support.tsx` (new) and `src/routes/not-found.tsx` (new), with tests beside them;
  both registered in `src/routes.ts` inside the public layout, the catch-all last.
- `src/components/NotFoundPage.tsx` (new); `components/subscribe/SubscribeErrorBoundary.tsx`
  uses it.
- `components/layout/GlobalFooter.tsx`, `routes/subscribe.tsx`, `routes/subscribe-done.tsx`: the
  links in D-4.
- NEU-3440 (not started) also edits `/subscribe` and the welcome mails. Whichever merges second
  rebases; neither depends on the other.

Backend:

- `billing/gateway.py`: D-6. `tests/unit/billing/test_gateway.py`: `BILLING_CONFIG` gains
  `support_email`, and one new case for it empty.
- `billing/billing_mail.py` and the ten template files: `support_url` and the line in D-4.
  `tests/unit/mail/test_templates.py` and the billing mail tests assert the line in each.
- `.env.example` and the comment at `docker-compose.prod.yml:318`: `SUPPORT_EMAIL` is required
  with `BILLING_ENABLED=true`.

Docs: `AGENTS.md` → *Billing* (the support address, D-2's "same address in both places", D-6)
and → *Frontend*; `CLAUDE.md` (the public route list, the catch-all, and the boot check's
description). `CONTEXT.md` already has **Support address**, added during the interview.

## Acceptance criteria

Each is checked in one sitting. Nothing here waits on a schedule.

1. `/support` renders the copy in D-3 with `mailto:support@backlotter.com` and
   `mailto:privacy@backlotter.com`, and links `/me/settings`, `/forgot` and `/privacy`.
   *`task fe:test -- src/routes/support.test.tsx`.*
2. The addresses in `terms.md` and `privacy.md` equal the constants, and `privacy.md` still has
   no support address. *A test beside `lib/support.ts`, plus the existing page tests.*
3. The footer links `/support`; `/subscribe` and both `/subscribe/done` states in D-4 link it.
   *`GlobalFooter.test.tsx`, `subscribe.test.tsx`, `subscribe-done.test.tsx`.*
4. A request for an unknown path answers 404 with the page in D-5 inside the public layout, and
   reports nothing. *`not-found.test.tsx`: the loader's response has status 404, the component
   shows "Page not found", and `Sentry.captureException` is not called. The existing
   `entry.server.test.tsx` covers `handleError`.*
5. `/subscribe`'s 404 while billing is off still reads "Page not found". *Its existing test.*
6. Boot with `BILLING_ENABLED=true` and `SUPPORT_EMAIL` empty raises
   `BillingConfigurationError` naming `SUPPORT_EMAIL`; with billing off nothing is checked.
   *`task test -- tests/unit/billing/test_gateway.py`.*
7. All five billing mails render the line in D-4 with `{PUBLIC_BASE_URL}/support`, in text and
   HTML, and the renewal notice still names the address. *The mail template tests.*
8. The pre-commit hook passes: backend suite, lint, typecheck, and the frontend's three.
9. After the merge deploys, from any terminal:

   ```bash
   curl -s https://backlotter.com/support | grep -c 'mailto:support@backlotter.com'
   curl -s -o /dev/null -w '%{http_code}\n' https://backlotter.com/no-such-page-neu-3406
   curl -s https://backlotter.com/no-such-page-neu-3406 | grep -c 'Page not found'
   ```

   *Prints `1` or more, then `404`, then `1` or more. Then open Bugsink's
   `upcoming-movies-frontend` project: no new issue names `/no-such-page-neu-3406`.*
10. The mailbox (D-8), by hand, after step 1 below. *A message from Tom's `tomboone.com` address
    to `support@backlotter.com` is in the inbox he reads; his reply to it arrives back at
    `tomboone.com` with `support@backlotter.com` as its sender.*
11. Production reads the address on both resources (D-7), after step 3 below. *From the
    kumadrome terminal, read-only; each prints `True`:*

    ```bash
    ssh vm-01 'docker exec $(docker ps -q --filter name=m23utbof9z9l4jrm74k400io | head -1) python -c "from email.utils import parseaddr; from upmovies.config import get_settings; print(parseaddr(get_settings().support_email)[1] == \"support@backlotter.com\")"'
    ssh vm-01 'docker exec $(docker ps -q --filter name=frohfcyncbl7f2frdvzw3jwb | head -1) python -c "from email.utils import parseaddr; from upmovies.config import get_settings; print(parseaddr(get_settings().support_email)[1] == \"support@backlotter.com\")"'
    ```

## Manual steps (after merge, walked with `/finishit`)

1. Google Admin: confirm `support@backlotter.com` delivers to Tom's inbox, or create it. If it
   is a group, allow senders outside the organization. In Gmail, add it under *Send mail as*.
2. Criterion 10's message and reply.
3. Coolify: set `SUPPORT_EMAIL=Backlotter <support@backlotter.com>` on `backlotter-api` and on
   `backlotter-worker`, and redeploy each. The worker's deploy is refused while a job runs.
4. Criteria 9 and 11.

No migration.

## Out of scope

- **The terms and privacy wording:** NEU-3405, merged. Neither page changes here.
- **Consent at purchase and the welcome mails' confirmation:** NEU-3440.
- **A support line in the non-billing mails** (verify, reset, digest, account deletion).
- **`privacy@backlotter.com`'s delivery.** The privacy policy has named it since NEU-1569; this
  page only repeats it.
- **A way for support to cancel, refund or correct an address from our admin.** By hand, as
  NEU-3405 and `AGENTS.md` → *Billing* describe.
- No validation ticket: no criterion is slow.

## Known limits

- The page ships before `BILLING_ENABLED=true` (launch order, project spec §6), so for a while
  it explains cancelling a subscription nobody can buy yet, as the terms do.
- With `SUPPORT_EMAIL` and `MAIL_REPLY_TO` both unset, "Reply to this email" reaches the
  sending-only address and bounces. D-6 and D-7 close that in production; a local or staging
  deployment with billing off can still be in that state.
- The constant and the setting are matched by hand. Changing the address means the constant, both
  legal pages, the Coolify value on two resources, and the Workspace alias.

References: Linear NEU-3406, NEU-3400, NEU-3414, NEU-3420, NEU-3418;
`NEU-3405-terms-and-privacy-for-subscriptions.md` (D-10).
