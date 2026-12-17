# bl: UX Audit Fixes — project spec

**Linear project:** [bl: UX Audit Fixes](https://linear.app/neuroticsasquatch/project/bl-ux-audit-fixes-4392622a837f) (P-NEU-139) · initiative backlotter · team Neuroticsasquatch
**Repo:** `backlotter`
**Decisions recorded:** none as ADRs yet. The tickets that change one are named in §5.
**Written:** 2026-12-16, from the [UX audit](https://claude.ai/artifact/8KizAtju3EC966G2rF8X2T), whose recommendations were all accepted that day. There was no interview.
**Verified against:** `main` @ 37f8618, for the eleven tickets in §4.

The eleven tickets in §4 are implemented from this spec plus their milestone's shared contracts.
The sixteen in §5 are labelled `planit`: this spec records what is already decided for them, and
`/planit` settles the rest.

## 1. Purpose

The audit found that Backlotter gives a studio credit edit on an unknown film the same space as a
trade story about a major one, and that some of its wording is wrong. Measured on production on
2026-12-16, at 390 × 844:

- Ten days of All updates took 64.6 phone screens.
- 92% of 30 days' updates sat under "Not yet reported (unconfirmed)", although 36.4% of those
  were `confirmed`.
- All 74 films with a `canceled` update showed as Announced.

**Goals**

- Film status and wording say what is true.
- A busy day on All updates takes three phone screens or fewer, with the biggest films first.
- Film, studio and people pages open with what readers came for.
- Text, links, navigation and search work comfortably on a phone.
- Changes that TMDB soon takes back no longer reach readers.

## 2. Scope

**In:** the two feeds (All updates and My feed), the film, person, studio and franchise pages, the
navigation and search around them, the digest wherever it repeats the same text or labels, and the
sweep's holds on changes that are often reversed.

**Out**

- Admin pages, the calendar's layout, and new data sources.
- Rewriting updates already published. New wording applies to new updates, and the old ones age
  off the feed.
- Correcting the stored TMDB status (ADR-0002). Only what we show changes.
- Two audit items, dropped after checking the code. Feed rows carry no posters, so a film without
  one needs no special row. Only 2 of 752 summaries open with "Deadline reports that".

## 3. Rules for every ticket

**UX-1 — One source for a film's stage.** `derive_arc_stage` (`src/upmovies/public/arc.py`) is the
only place a stage is worked out, from TMDB data and never from a news event (NEU-452). Today that
is the status alone; NEU-3064 adds the US date. The film page, search and the digest read its
answer.

**UX-2 — One source for update text.** A catalog update's sentence is written in
`src/upmovies/synthesize/deterministic.py`. Every PR that changes a template bumps
`TEMPLATE_VERSION` by one from whatever it finds on `main`, and updates
`test_template_version_bumped`. No ticket adds a backfill.

**UX-3 — Labels live twice.** The frontend's `components/film/labels.ts` and the digest's
`digest_sender.py` repeat each other. Change both in one PR.

**UX-4 — The glossary moves with the screen.** A PR that makes a `CONTEXT.md` entry untrue updates
that entry.

**UX-5 — Server and first client render agree.** Nothing in this project may introduce a hydration
mismatch. Entity pages stay the same for every visitor, because they are edge-cached (ADR-0029).

**UX-6 — Deploys land in either order.** The API and the Worker deploy separately, and an entity
page can be an hour old. A frontend must render an API value it does not know, and an API must not
need a frontend that is newer than it.

**UX-7 — How criteria are checked.** A change is proved by the tests its ticket names, then by
looking at the deployed page. "After deploy, the first new update shows …" needs one sweep that
found such a change. If the latest sweep found none, the unit tests and one
`render_summary(...)` call in the deployed container's shell stand in for it. Nobody waits for TMDB
to change.

## 4. Tickets to build from this spec

### 4.1 NEU-3063 — Canceled films say Canceled (M1)

**Why.** `_STATUS_BASELINE` has no `Canceled` entry, so a canceled film falls back to `announced`
while its own update says it was canceled.

**UX-8 — `Canceled` maps to the existing `canceled` stage.** Add the one entry to
`_STATUS_BASELINE`. `ARC_STAGES` and the event ranking do not change. Two comments in `arc.py` say
no film is ever in this stage: the one in `ARC_STAGES`, and the one on `canceled` in
`_EVENT_STAGE`. Both go.

**UX-9 — Every reader learns the value in the same PR.**

| Reader | Change |
|---|---|
| `frontend/src/api/types.ts`, `ArcStage` | add `"canceled"` |
| `components/film/labels.ts`, `ARC_STAGE_LABELS` | add `canceled: "Canceled"` |
| `components/film/labels.ts`, `ARC_STAGES` | **unchanged.** It is the stepper's four steps, and Canceled is not a step |
| `components/film/FilmHeader.tsx` | for `canceled`, a **Canceled** banner in place of `ArcStepper` |
| Search rows and title parentheticals | nothing to do: they read `arcStageLabel` |
| `digest_sender.py`, `ARC_STAGE_LABELS` | add `"canceled": "Canceled"` |

The banner is text, not colour alone, and sits where the steps sat, beside the poster.

**Either deploy order works (UX-6).** An older frontend reads the unknown value as "Announced" and
draws the steps with none of them filled. That is today's wrong label for a few minutes, not an
error.

**Rejected:** deriving it in the frontend from a `canceled` event. Search results carry no events.

**Not in scope:** In development (NEU-3083) and films marked Released too early (NEU-3064).

**Checks**

- `tests/unit/public/test_arc.py` covers `Canceled`.
- A frontend test renders the header for `canceled` (banner, no steps), and another for a value
  the build does not know (no error).
- A frontend test and a digest test cover the parenthetical falling back to "Canceled".
- On production: the "96 Part 2" page shows the banner, and a canceled film with no release year
  shows "Canceled" in search. Film pages are cached for an hour; the new build has its own cache
  key, so a merge that also deploys the frontend shows at once.

### 4.2 NEU-3065 — Drop "(unconfirmed)" from the heading (M1)

**Why.** More than a third of the updates under the heading are confirmed. NEU-1406 chose a heading
with no claim about certainty, and commit `fcceec7` added the qualifier back.

**UX-10 — The heading reads "Not yet reported", everywhere.** Remove `NOT_YET_REPORTED_QUALIFIER`
from `labels.ts` and from `digest_sender.py`, and everything that only existed to carry it: the
`qualifier` props on `SectionHeading` and `SectionWrapper`, and the `section.qualifier` branches in
the digest's `body.html` and `body.txt`. Its four frontend users are `FeedDayGroups`,
`TimelineDayGroups`, `EventTimeline` and `EntityActivity`. Comments that explain the qualifier
(`labels.ts`, `FeedDayCard.tsx`, `UpdateTypeGroups.tsx`, `digest_sender.py`) go with it.

**Leave the other "(unconfirmed)" alone.** `lib/format.ts` prints it after a release date that has
no displayable market. It is a different statement, and it is true.

**Rumored casting in the section has no marker** until NEU-3082's headings ship. That is accepted:
a missing caution beats a wrong one on confirmed facts. Do not bring per-update labels back here.

**Checks**

- Component tests for All updates, My feed, a film page and an entity page assert the bare heading.
- A digest test asserts it in both the HTML and the text body.
- `grep -rn NOT_YET_REPORTED_QUALIFIER src frontend/src tests` finds nothing.

### 4.3 NEU-3074 — Label only what is unconfirmed (M1)

**Why.** 137 of 145 news items over 30 days were `confirmed`. A label on nearly everything hides
the few that matter.

**UX-11 — A confidence label shows only when confidence is not `confirmed`.** Two components draw
it: `EventCard.tsx` (film, studio and people pages) and `FeedEvent` in `FeedDayCard.tsx` (both
feeds). `confidenceLabel` keeps its rule that an unknown value reads as unconfirmed. The
`confirmed` pill style goes, since nothing uses it. `showConfidence` stays: it keeps the label off
Not yet reported.

The digest already marks only `rumored` items, so it does not change.

Update **Confidence badge** and **Demotion** in `CONTEXT.md`: the badge is now an `unconfirmed`
marker on In the news items, not a pill on every card.

**Checks:** tests for `confirmed` (no label), `rumored` (label) and an unknown value (label), in
both components. On production, All updates, My feed, a film page and a studio page show no
"confirmed" label.

### 4.4 NEU-3067 — Country names in release date updates (M1)

**Why.** "IN wide release date moved from…" reads as the word "in".

**UX-12 — One template, with a colon after the market:**

> India: wide release date moved from 14 August 2026 to 21 August 2026.
> US: wide release date set to 14 August 2026.

The US keeps "US" and takes the colon too, so a card naming several markets reads the same way
throughout. The verbs (`set to`, `moved`, `slipped`) do not change.

**UX-13 — The sweep passes the name in.** `ReleaseDateChanged` gains the market's display name
beside `region`, and the renderer stays pure. The phase that builds it
(`ingest/sweep/release_events.py`) reads the stored name by outer-joining
`catalog.production_country` on the code, and gets the display form from `country_display_name`
(`public/country.py`). Two details:

- **The US is an exception.** `country_display_name("US", …)` answers "USA", which is right in a
  title's parenthetical and wrong here. Handle it where the sentence's name is chosen, and leave
  `COUNTRY_DISPLAY_NAMES` alone.
- **A missing name falls back to the code.** `country_display_name` already does this, and the
  outer join must not drop the change.

`scripts/prune_physical_release_cards.py` also builds these through `render_change`. It must still
run.

**UX-14 — `subject_key` and `region` stay codes.** Later stories are matched against them.

**UX-15 — The digest reads this sentence back, so its check changes too.**
`change_from_summary` (`digest_sender.py`) looks for `"US {bucket} release date set to"` to decide
whether a date on the slate is marked new or moved, when the change itself was not stored. After
this ticket new updates say `"US: {bucket} release date set to"`. It must accept **both** forms:
cards written before the deploy stay inside the 7-day marker window.

**Rejected:** translating codes in the frontend. The digest prints the same stored text.

**Checks**

- `tests/unit/synthesize/test_deterministic.py`: a US date, a non-US date, a slip, several markets
  in one update.
- A sweep test: a country with no stored name falls back to its code.
- `tests/unit/app/test_digest_ranking.py`: `change_from_summary` on the old form, the new form, and
  another market's "set to", which must not count as the US.
- After deploy, per UX-7, a new non-US update on All updates shows a country name.

### 4.5 NEU-3073 — Credit updates are worded as listings (M1)

**Why.** "X departs the cast." states as fact something nobody reported. 8.3% of 1,589 casting
updates that began as a TMDB change were later reversed.

**UX-16 — The wording.** With several names, "is" becomes "are" and the noun is plural.

| Role | Added | Removed |
|---|---|---|
| Director | X is now listed as director. | X is no longer listed as director. |
| Writer | X is now listed as writer. | X is no longer listed as writer. |
| Cast | X is now listed in the cast. | X is no longer listed in the cast. |
| Cast, one name, role known | X is now listed in the cast as Y. | — |
| Crew | X is now listed in the crew. | X is no longer listed in the crew. |
| Company | X is now listed as a production company. | X is no longer listed as a production company. |
| Several | A and B are now listed as directors / writers / production companies; … in the cast; … in the crew. | A and B are no longer listed … |

The templates are `_render_role`, `_render_detached_role`, `_render_companies` and
`_render_company_detachments`. Billing order, clause order and the rule that the film is never
named all stay. Franchise wording stays.

**Beat labels do not change here.** "Casting", "Cast departure", "Studio attached" and the rest are
labels, not sentences, and NEU-3082 reworks them.

**The removal-split migration re-renders with the live templates**, which its spec accepted
(`bl-not-yet-reported-by-type-project-spec.md`, NR-12). So
`tests/integration/test_migrations.py` expects the new sentences on the cards it re-renders, and
the old ones on the cards it leaves alone.

**Order:** NEU-3067 and NEU-3073 edit the same file and the same version constant. Do one after the
other.

**Rejected:** "according to TMDB" in each sentence. The section heading can say it once.

**Checks**

- `tests/unit/synthesize/test_deterministic.py` covers every row, with one name and with several.
- A test asserts no credit or company sentence contains "attached", "join" or "depart".
- After deploy, per UX-7, new casting updates use the new wording.

### 4.6 NEU-3072 — Names keep their capitals (M1)

**Why.** `globals.css` lowercases `h1` to `h6`, so names read "pedro pascal" and "universal
pictures".

**UX-17 — One shared class or small component for a heading that holds a name**, which turns the
lowercase off and keeps the monospace font. The base rule stays: our own headings are lowercase on
purpose. Today exactly three headings on reader pages hold a name, all `h1`: `FilmHeader.tsx`,
`routes/person.tsx` and `EntityPage.tsx` (studio and franchise). A later heading that holds a name
uses the same class.

**Not in scope:** text sizes, admin pages, and the `uppercase` labels that are not headings.

**Checks:** a component test that each of the three headings carries the class. On production, a
film, person, studio and franchise page show the name as written, with "recent activity" and
"release dates" still lowercase.

### 4.7 NEU-3075 — Three days at a time (M2)

**Why.** Ten days took 64.6 screens and 4,956 page elements on a phone.

**UX-18 — `DAYS_PER_PAGE` becomes 3**, in `frontend/src/lib/global-feed.ts`. All updates' loader,
its "View more" and My feed all read it already. The button and the API's default of 10 stay.

Both endpoints count days that have something to show, so a page is never three empty days, and My
feed reaches older days by construction. `offset` counts the days already on screen. The ticket
proves both with tests and adds no code for them.

**Rejected:** loading on scroll. It keeps the footer out of reach.

**Checks:** for each feed, a test that "View more" asks for `limit=3&offset=3` and renders no day
twice. A My feed test whose first page holds only old days. On production, each feed opens on three
days.

### 4.8 NEU-3068 — Open the plot (M3)

**Why.** A visitor who does not know the film has to open a section to learn what it is about.

**UX-19 — The plot is open text under its heading, cut to three lines by CSS**, with a "More"
button when there is more. `FilmPlot.tsx` stops using `CollapsibleSection`.

- The full text is always in the HTML. Only CSS shortens it.
- Whether the text overflows is known only in the browser. The server renders the cut text with no
  button. After load the component measures, and shows the button only when the text overflows. It
  measures again when the width changes.
- "More" is a real `<button>` with `aria-expanded`. Open, it reads "Less".
- No overview means no section.

**Rejected:** the existing collapsible section, opened by default.

**Not in scope:** where the plot sits, which is NEU-3071.

**Checks**

- A test that the server-rendered HTML holds the whole plot.
- Component tests for overflow (button, keyboard, `aria-expanded`), no overflow (no button) and no
  overview (no section). jsdom has no layout, so the tests stub the measured heights.
- On production at 390 wide, a long plot shows three lines and "More", and a short one shows no
  button.

### 4.9 NEU-3080 — Spike: the Cloudflare check on studio pages (M3)

**No code and no rule change.** The result is written on the ticket: the rule's name and what it
covers, challenges issued and passed over the last 7 days, whether Googlebot and Bingbot are
exempt, and one recommendation (leave, narrow or replace), with a follow-up ticket if something
should change.

What is known: the check appeared on the Universal Pictures page on 2026-12-16 in an automated
browser, where it stayed, and in an ordinary Chrome, where it cleared within seconds. `/feed` and
`/calendar` did not show it. It is probably deliberate, since these pages are scraped heavily. Bot
Fight Mode is ruled out as a replacement because it blocks Uptime Kuma.

**It needs Tom's Cloudflare dashboard** (Security → Events for the zone), so it is walked with him
and not run unattended.

### 4.10 NEU-3081 — The logo link's name (M4)

**UX-20 — The link's accessible name is "backlotter production log"**, the visible words in order.
Keep the `aria-label` in `GlobalHeader.tsx`, because the wordmark is split across two elements.
Nothing visible changes.

**Checks:** `GlobalHeader.test.tsx` asserts the exact name. Lighthouse's
`label-content-name-mismatch` passes on `/feed` and `/calendar`.

### 4.11 NEU-3087 — Say that following an actor shows smaller roles (M5)

**Blocked by NEU-3082**, which creates the Cast and crew changes group this sits under. Use
whatever name and component that ticket ships.

**Why.** `catalog/seed_grade.py` limits the main feed to directors, writers and the top five billed
cast. Smaller roles are published only for people somebody follows (NEU-1416), and nothing on the
feed says so. The need comes from us, not from reader research.

**UX-21 — One line, once, on All updates only:** "Follow an actor to see every role they take,
however small." It sits below the Cast and crew changes group of the newest day that has one. If no
loaded day has one, it does not show. All updates is `GlobalFeed`, so a signed-out visitor on `/`
sees it too. My feed never does.

**UX-22 — Where "Follow an actor" links**, by `useFollowAccess()`:

| Access | Link |
|---|---|
| `anonymous`, and `hinted` until the account resolves | `/signup` |
| `locked` | `/me/follows`, which already explains that follows are not open yet |
| `ready` | `/me/follows` |

**Rejected:** publishing smaller roles on the main feed, which adds the most where there is already
too much.

**Checks:** a test for each access state's link, one that two days with the group show one line,
one that no group shows none, and one that My feed has none.

## 5. Already decided for the `planit` tickets

These points are settled, and `/planit` should not ask about them again. Everything listed under
"To settle in planning" in a ticket is still open, and the ticket has the detail.

| Ticket | Decided | Changes |
|---|---|---|
| NEU-3064 | A film does not read Released while its first US theatrical date is ahead. Until then it reads Wrapped, with "Opens Dec 18". **Planned 2026-12-16** in `NEU-3064-released-means-opened.md`, which also makes an opened film read Released | |
| NEU-3083 | Rumored and Planned films read "In development". **Planned 2026-12-16** in `NEU-3083-in-development-stage.md`, which drops Announced as a stage and keeps NEU-452 | |
| NEU-3066 | Company changes leave the main feed and go to the studio's followers, unless a trade reported them. **Planned 2026-12-16** in `NEU-3066-follower-only-studio-and-franchise-changes.md`, which gives franchise changes the same rule | ADR-0019 |
| NEU-3082 | "Not yet reported" is replaced by headings that say what each group holds: Film updates, Cast and crew changes, Studio and franchise changes. **Planned 2026-12-16** in `NEU-3082-update-groups.md`, which also drops the type headings inside the old section and removes the printed explanation, leaving NEU-3086 the info buttons | Glossary, ADR-0014 |
| NEU-3086 | The printed explanation goes from all four places, behind an "i" button that works by tap, mouse and keyboard and never by hover alone. The sentence under Follow shows only to people who follow nothing. **Planned 2026-12-16** in `NEU-3086-info-buttons.md`, which puts one button on each page instead of one per heading, and moves the release-dates caption behind one too | ADR-0024, ADR-0026 |
| NEU-3069 | Films in a group are ranked by TMDB popularity, with the title only breaking ties. All updates, My feed's Films block and the digest agree. The intro becomes "The day's biggest film news and updates." **Planned 2026-12-16** in `NEU-3069-films-by-popularity.md`, which drops kind of update as a second step | |
| NEU-3084 | On All updates, five films per group per day, one row per film, then the rest in place. In the news is never limited. **Planned 2026-12-16** in `NEU-3084-five-films-per-group.md`, which reuses the fold of NEU-3071 ("Show all N") and leaves My feed and the digest whole | NR-6 of `bl-not-yet-reported-by-type`, glossary |
| NEU-3070 | Studio, franchise and people pages lead with recent activity, and long lists fold. **Planned 2026-12-16** in `NEU-3070-entity-page-order.md`, which also files each film by the date its row shows | EF-17 and EF-18 of `bl-entity-follows` |
| NEU-3071 | On film pages the plot and latest updates come before cast, crew and companies. **Planned 2026-12-16** in `NEU-3071-film-page-order.md`, which also settles the "Show all" fold for NEU-3070 | Glossary |
| NEU-3085 | Those pages show updates as one flat dated list. **Planned 2026-12-16** in `NEU-3085-flat-update-list.md`, which dates every row by the day it happened, studio and people pages included, and leaves My feed alone | ADR-0016, EF-18 of `bl-entity-follows`, glossary |
| NEU-3079 | Navigation and search are reachable from anywhere on a phone. **Planned 2026-12-16** in `NEU-3079-phone-bottom-bar.md`, which adds a bottom bar with full-screen search, on the public pages and on Follows, Import and Settings | Glossary |
| NEU-3088 | Update text is 15 to 16 pixels and labels at least 12. Every target is at least 24 pixels, and 44 for the main ones. **Planned 2026-12-16** in `NEU-3088-text-and-tap-sizes.md`, which sets 15 pixels at every width, makes a film row one link, and lets a heavy news day pass three screens | |
| NEU-3077 | "Shooting has started" waits 72 hours, and publishes only if the film is still in production. Wraps, cancellations and release dates are not held. **Planned 2026-12-16** in `NEU-3077-hold-shooting-has-started.md`, which reuses `SWEEP_CREDIT_QUARANTINE_HOURS` and also stops updates for films TMDB moves back from Post Production or Released | ADR-0014, glossary, EF-6 of `bl-entity-follows` |
| NEU-3078 | Was: credit changes wait longer on films whose credits keep flipping. **Planned 2026-12-16** in `NEU-3078-billing-moves-are-not-news.md`, which measured that hold and dropped it (it stops 3% of reversals). Instead, a cast member who only moves in or out of the top five billed is not reported as joining or leaving, and the old false updates are corrected once | Glossary |
| NEU-3076 | One company replacing another is one update, "B replaces A as a production company." Within the same group it is none. **Planned 2026-12-16** in `NEU-3076-company-swap.md`, which tells a group by name and a short list, since TMDB's parent field is almost always empty | Glossary, EF-5 of `bl-entity-follows` |
| NEU-3089 | **Dropped 2026-12-16**, with the indie option it carried: sorting and the limit are enough without a US filter. The numbers, and what would reopen it, are in §7 | |

## 6. Order

There is no deploy order inside a ticket (UX-6). Between tickets:

1. **M1 first**, because later layout work shows these labels more prominently. All six tickets
   here can start now. NEU-3067 and NEU-3073 go one after the other.
2. **NEU-3075, NEU-3068, NEU-3080 and NEU-3081** wait for nothing.
3. **M2 in order:** NEU-3066, then NEU-3082, with NEU-3069 beside them, then NEU-3084.
4. **NEU-3087** waits for NEU-3082.

| Milestone | From this spec | `planit` |
|---|---|---|
| M1 — Say what is true | NEU-3063, 3065, 3074, 3067, 3073, 3072 | NEU-3064, 3083 |
| M2 — Shorten the feed | NEU-3075 | NEU-3066, 3082, 3086, 3069, 3084 |
| M3 — Film, studio and people pages | NEU-3068, 3080 | NEU-3071, 3070, 3085 |
| M4 — Comfortable on a phone | NEU-3081 | NEU-3079, 3088 |
| M5 — Less noise, more choice | NEU-3087 | NEU-3077, 3078, 3076, 3089 |

Blockers live in Linear, and each milestone's shared contracts are in its description there.

## 7. Known unknowns

- **How many visitors meet the Cloudflare check.** NEU-3080 answers it.
- **Whether sorting and the limit are enough without a US filter.** Answered on 2026-12-16, after
  NEU-3084 shipped: they are, and NEU-3089 is dropped. Tom decided it from the newest 31 days of
  All updates on production (17 November to 17 December UTC), laid out with today's film order and
  fold. "US or English" means a US origin country or English as the original language.

  | Film rows | Rows | US or English |
  |---|---|---|
  | Everything published | 1,277 | 45% |
  | **Shown while folded** | 407 | **68%** |
  | In the news | 143 | 92% |
  | Film updates, shown while folded | 137 | 63% |
  | Cast and crew changes, shown while folded | 127 | 47% |

  On the 27 days with ten rows or more, the filter would remove a median of 5 of the 14 rows shown,
  mostly the better-known foreign films, and bring up a median of 4 that are folded today. Those
  have a median popularity of 0.8, against 2.6 for the US or English films already showing, and
  none reaches 5. Reopen it if readers ask for it, or if the 68% falls below half over 30 days.
- **How readers take the gap with no marker on rumored casting** (§4.2). Accepted without a
  measurement. NEU-3082 closes it.
