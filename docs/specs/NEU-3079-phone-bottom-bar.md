# NEU-3079 — A bottom bar and full-screen search on phones

**Ticket:** NEU-3079 · **Story:** NEU-3096 · **Project spec:** `bl-ux-audit-fixes-project-spec.md`
(UX-4 to UX-7 apply) · **Milestone contracts:** M4 — Comfortable on a phone ·
**Blocked by:** nothing · **ADRs:** none new; 0026 and 0029 stand.

Written by `/personal:planit NEU-3079` on 2026-12-16, from an interview with Tom, who tried both of
the ticket's layouts in a [throwaway prototype](https://claude.ai/artifact/Myb1pxbFaiB9X29KtBX7Lr).
Where this file and the ticket differ, this file governs. It goes further than the ticket on which
pages have the bar (D-5) and on marking Updates (D-6).

## Problem

On a phone the main pages are behind the menu icon, and the search box scrolls away. Finding a film
from partway down a feed means going back to the top.

**Evidence.** Measured on production at 390 × 844 on 2026-12-16: the header is sticky and 77 pixels
high, and the search box scrolls away. `PrimaryNav` is `hidden md:block`, and `PublicLayout` renders
`SearchBox` below the header. That readers miss the links is the audit's judgment, not measured.

## Decisions

"Phone" means narrower than Tailwind's `md` (768 pixels), where the header already switches to the
menu icon. Most phones held sideways are wider than that, so they get the wide layout and no bar.

**D-1. A bottom bar, fixed to the bottom of the screen on phones.** Its items come from
`navItemsFor(access)`, the same list as the wide nav, then Search:

| Access state | Items |
|---|---|
| `anonymous`, `locked` | Updates, Calendar, Search |
| `hinted`, `ready` | My feed, All updates, Calendar, Search |

- Each item has an icon over its label, the labels are 12 pixels, and the items share the width
  equally. The row is 56 pixels high, above the home indicator's space.
- The pages are links. Search is a button.

**D-2. The header stays as it is**, sticky and the same height. On a page with the bar, the menu on
phones holds only the account links. On a page without it, the menu keeps the nav links too.

**D-3. Search fills the screen on phones.** It opens over the page with the cursor in the field and
the keyboard up. The box under the header is gone on phones and unchanged on wide screens.

- Results are the same four groups, in the same order, with the same loading, empty and failed
  states as today. Enter opens the highlighted result, or the first.
- Cancel and Escape close it. Focus goes back to the Search button, and the page is where it was.
- Choosing a result closes it, including a result for the page already open.
- Hiding the keyboard keeps the query and the results.
- Every result can be scrolled clear of the keyboard.
- It opens empty each time.

**D-4. Back does what the browser does.** Search adds nothing to the history. In current Android
Chrome, Back closes a browser dialog. On an iPhone, swiping back leaves the page.

**D-5. Where the bar shows:**

| Pages | Bar |
|---|---|
| Every route under `public-layout.tsx`, error and busy pages included | yes |
| `/me/follows`, `/me/import`, `/me/settings` | yes |
| `/login`, `/signup`, `/waitlist`, `/forgot`, `/reset`, `/verify`, `/email-change`, `/welcome`, `/debug/error` | no |
| `/admin/*` | no |

**D-6. The current page is marked** by weight and colour, and by `aria-current="page"`. For
`anonymous` and `locked`, **Updates is marked on `/feed` as well as `/`**, because both show the same
page. The wide nav uses the same rule, so it changes there too. Film, person, studio, franchise,
legal and account pages mark nothing.

**D-7. Nothing is covered.**

- The page ends with enough space that the whole footer clears the bar.
- The bar's items sit above the home indicator.
- Toasts appear above the bar.
- A link reached with the keyboard is not left behind the bar.
- The bar hides while a text field on the page has focus. Android shrinks the page when the keyboard
  opens, which would otherwise put the bar on top of it.
- The verify-your-email banner is at the top, under the header, so the bar never meets it.

## Rejected

- **Links in a second header row, with a search icon.** The sticky header grows to about 109 pixels,
  and everything is at the far end from a thumb.
- **Letting the header scroll away.** It would give back 77 pixels, but the logo and the account menu
  would be at the top of the page only. Tom chose to keep it. Header and bar together take about 168
  of 844 pixels on an iPhone.
- **Keeping the search box on phones as well.** Two ways to search, and 64 pixels on every page.
- **Search jumping to the box at the top.** The reader loses their place.
- **A history entry so that Back always closes search.** React Router would treat each opening as a
  visit to the same address and load the page's data again unless stopped.
- **The bar on public pages only** (the ticket). It would vanish when a reader opens Follows.
- **The bar on login and signup.** It offers ways out of a form the reader is filling in.

## What changes

Frontend only. No API, cookie, setting or digest change. Paths are under `frontend/src/`.

- **New bottom bar component** in `components/layout/`, hidden from `md` up.
  - Both layouts render it. `PublicLayout` always does. `SpaLayout` does on `/me/*`. Keep that rule
    in one place, because the menu asks the same question (D-2).
  - Put it right after the header in the document, so a screen reader meets it early.
  - It is a `nav` named "Mobile navigation", the name the menu's nav uses today. The two are never on
    one page.
  - Icons are inline SVG or `lucide-react`, which is already a dependency, and hidden from assistive
    technology.
  - It sits at the header's layer (`z-40`), so info panels open over it (`z-50`).
- **`components/search/SearchBox.tsx`**: split what it does from how it is laid out, so the box and
  the full-screen search share one implementation.
  - Both are in the document at once, so `search-q`, `search-listbox` and `search-opt-N` can no longer
    be fixed ids.
  - The box clears itself on blur. The full-screen search must not, because iOS blurs the field when
    the keyboard is hidden.
- **Full-screen search**: use the browser's `<dialog>` and `showModal()`, not the Radix dialog. It
  gives D-4's Android behaviour, Escape, focus return and an inert page with no extra code. Open it
  and focus the field **inside the tap handler**, because iOS raises the keyboard only then.
- **`components/layout/MobileMenu.tsx`**: leave out the nav links where the bar shows, along with the
  line that separates them from the account links. A page without the bar is unchanged.
- **`components/layout/nav-items.ts` and `NavItemLink.tsx`**: an item can be current on a second path,
  for Updates on `/feed`. Do not widen `href` or `activePath` for everyone: for `ready` readers, `/`
  and `/feed` are different pages.
- **`routes/public-layout.tsx`, `routes/spa-layout.tsx`**: the bar, the space below the footer, the
  toast offset (`mobileOffset` in `sonner`), and the search strip hidden below `md`. Their comments
  describe the old arrangement and need updating.
- **`root.tsx`**: add `viewport-fit=cover`, without which `env(safe-area-inset-bottom)` is 0. The page
  then also runs under the notch when the phone is sideways, so `body` needs the left and right
  insets as padding.
- **`styles/globals.css`**: the bar's height in one custom property, used by the bar, the space below
  the footer, the toast offset and `scroll-padding-bottom`.

**Server render (UX-5).** The bar reads `useFollowAccess()`, as the wide nav does, so the server and
the first client paint agree with and without the timeline hint. Entity pages stay the same for every
visitor without the hint, so the edge cache does not change (ADR-0029).

**NEU-3081 is in progress** and changes the logo link in `GlobalHeader.tsx`. This ticket does not
touch that link.

Written with this spec, to land in the same PR: the **Bottom bar** entry in `CONTEXT.md`, and the
NEU-3079 row in the project spec.

## Acceptance criteria

| # | Criterion | Verified by |
|---|---|---|
| 1 | The bar has D-1's items for each of the four access states | component test |
| 2 | The current page has `aria-current="page"`: each item on its own page, Calendar on all four calendar addresses, Updates on `/` and `/feed` for `anonymous` and `locked`. For `ready`, only All updates on `/feed`. Nothing on a film page | component test; `nav-items.test.ts` |
| 3 | The server render has the two-page bar without the hint and the three-page bar with it, and hydrates without a warning | `public-layout.ssr.test.tsx` |
| 4 | The bar shows on D-5's pages and no others. Where it shows, the menu has no nav links, and elsewhere it still has them | layout tests for both layouts; `MobileMenu.test.tsx` |
| 5 | Search opens focused and empty. Cancel, Escape and choosing a result close it. A blur keeps the query and results. Enter opens the first result | component test |
| 6 | The wide search box behaves as before | the existing `SearchBox.test.tsx` |
| 7 | No id appears twice on a public page | test that renders the public layout with search open |
| 8 | At 390 × 844, scrolled halfway down `/feed`, every item is on screen and at least 44 pixels high. At the end of the page the whole footer is above the bar. A toast is above the bar | measured in a browser before the PR, with the numbers in it |
| 9 | On an iPhone, tapping Search brings up the keyboard with no second tap, the last result can be scrolled clear of it, and the bar's items clear the home indicator. Sideways, nothing is under the notch | iOS Simulator, Safari, before the PR, with screenshots in it |
| 10 | Lighthouse's mobile accessibility score on `/feed` and `/calendar` does not fall | run before the PR and compare with production |

jsdom has no layout and no `showModal()`, so the tests stub the dialog's methods, and criteria 8 and 9
cannot be unit tests.

**Production checks, right after deploy**, at 390 × 844 or on an iPhone:

1. Signed out on `/feed`: the bar shows Updates, Calendar and Search, with Updates marked. Scroll
   down, search for a film and open it. The film page has the bar with nothing marked.
2. Signed in with access, reload `/`: the bar has four items from the first paint and does not
   change. The console shows no hydration warning.
3. `/me/follows` and `/me/settings` have the bar. `/login` and `/admin/ingest` do not, and their menu
   still has the nav links.
4. At 1280 pixels wide there is no bar, and the search box is under the header.

Nothing here waits for a scheduled run or for new data, so there is no validation ticket.

## Out of scope

- The wide layout, apart from marking Updates on `/feed`, and the admin pages.
- The header's height and its "production log" line.
- Search on wide screens for the account pages, which have none today.
- What search finds, and how it ranks it.
- Text and tap sizes elsewhere, the menu's rows included (NEU-3088).

## Known limits

- **Android's keyboard and Back button are not proven.** There is no emulator on the Mac, so Android
  gets Chrome's device emulation, which shows layout only. Tom accepted this.
- **Opening the keyboard from the tap handler is the expected iOS behaviour, not yet tested here.**
  Criterion 9 is the test. If `<dialog>` fails it, another dialog is fine as long as D-3 holds.
- **The bar can change from three items to four once**, for a reader with access on a device with no
  hint yet, and the other way for an expired hint. The wide nav does the same today.
- **Search does nothing until the page's script has loaded**, as today. The links work without it.
