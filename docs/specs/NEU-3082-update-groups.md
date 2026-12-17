# NEU-3082 — Headings say what each update is

**Ticket:** NEU-3082 · **Story:** NEU-3092 · **Project spec:** `bl-ux-audit-fixes-project-spec.md`
(UX-3 to UX-7 apply) · **Builds on:** NEU-3066 and NEU-3069, both merged · **Blocked by:** nothing ·
**Blocks:** NEU-3084, NEU-3085, NEU-3086, NEU-3087 · **ADRs:** 0014 (amended with this spec);
0016, 0022 and 0029 stand.

Written by `/personal:planit NEU-3082` on 2026-12-16, from an interview with Tom. Where this file
and the ticket differ, this file governs.

## Problem

"Not yet reported" promises a story that almost never comes: 56 of 4,285 TMDB-sourced updates more
than 30 days old (1.3%) ever got one. It also puts confirmed facts and unverified credits under one
heading, so a reader cannot tell how far to trust either.

**Evidence.** From the public feed API on 2026-12-16, the newest 30 days with updates (17 November
to 16 December), unreported updates only:

| Group | Updates | Confidence |
|---|---|---|
| Film updates | 609 | all `confirmed` |
| Cast and crew changes | 652 | all `rumored` |
| Studio and franchise changes | 0 | follower-only since NEU-3066 |
| Any other type | 0 | |

Those updates make 1,131 film rows when each film gets one row per group and day. 126 of them (11%)
hold more than one type of change.

## Decisions

**D-1. Every update is in one update group.** In this order:

| Group | Holds | Note under the heading |
|---|---|---|
| In the news | any update with a linked story (`news_backed`) | none; each line names its outlet |
| Film updates | `now_available`, `trailer`, `release_date`, `production_start`, `production_wrap`, `canceled` | From TMDB |
| Cast and crew changes | `casting`, `cast_removed`, `crew_attached`, `crew_removed` | Listed on TMDB, not verified |
| Studio and franchise changes | `company_attached`, `company_removed`, `collection_attached`, `collection_removed` | Listed on TMDB, not verified |
| Other updates | any type not listed above | Listed on TMDB, not verified |

- Without a story, the update's **type** picks its group. Its confidence never does.
- An update moves to In the news the day a story joins it, as today.
- A group with nothing in it does not show. Headings carry no count (NEU-3084 settles counts).

**D-2. The groups replace the type headings.** Now available, Release date, Cast, Attached and the
rest go. A film has one row per group per day, holding all its lines for that group. Films keep film
order (NEU-3069), and lines keep today's order within a row.

**D-3. The note is one small line under the heading**, once per group per day, on the site and in
both bodies of the digest.

**D-4. My feed's blocks use the same groups.** Under People, Studios and Franchises a role is in
Cast and crew changes, a company or collection change in Studio and franchise changes, and a
cancellation in Film updates. The sentence says whether someone joined or left. An entity with
updates in two groups has a row in each.

**D-5. Film, person, studio and franchise pages get the same groups and notes** inside each day.
NEU-3085 replaces that layout later. Until then, no page says "Not yet reported".

**D-6. Type labels and badges.** In the news keeps its type label on every line and the
`unconfirmed` badge where it applies. Other groups show neither, on any surface. The one exception
is Other updates, which keeps the type label because its heading names nothing. Film pages lose the
label on unreported updates, which they show today.

**D-7. The printed help paragraph goes now**, from All updates, My feed (its loading state
included), film pages and entity pages. Its sentence names the retired heading, and the notes do its
job. All updates keeps its first sentence, "The day's biggest film news and updates." NEU-3086 keeps
the info buttons and the sentence under Follow.

**D-8. JustWatch is credited on the row of the film it applies to**, as In the news already does.
The credit at the foot of Now available goes. An entity row never carries one.

## Rejected

- **Renaming the section and keeping it whole** ("From TMDB"). A confirmed date and an unverified
  credit would still share a label.
- **Keeping the type headings inside each group.** A film with two kinds of change would appear
  twice, film order would hold only within a type, and NEU-3084 would remove them.
- **A type label on every line instead.** Nearly all of them repeat the sentence.
- **The note inside the heading bar, or on every line.** The first wraps at 390 pixels, and the
  second repeats about 20 times a day per group.
- **Attached and Detached inside My feed's blocks,** or no group heading there at all. The first
  keeps a level the rest of the site loses. The second puts a confirmed cancellation under "not
  verified".
- **Unknown types in Film updates, or hidden.** The first could show an unverified change with no
  warning. The second breaks UX-6.
- **One JustWatch credit under the group.** It can sit 30 films below the update it credits, and
  NEU-3084 folds the group.
- **Grouping by confidence.** It gives the same result today, but a group would then not hold one
  kind of thing.

## What changes

There is no API or database change.

### Frontend

- **`lib/feed-groups.ts`.** One ordered list of update groups and one `event_type` to group map,
  with Other updates as the fallback. Keep it a `Map`, so a type named like an `Object.prototype`
  member still falls through. They replace `UPDATE_TYPES`, `ENTITY_UPDATE_TYPES`, both type maps,
  `UpdateTypeMap` and the map argument of `groupByUpdateType`.
  - The day layout becomes blocks, then groups, then rows. `layoutFeedDay`, `layoutTimelineDay`,
    `filmsInReadingOrder` and `dayPosterLeads` follow it, so the poster strip reads in the new order
    with no rule of its own.
  - A row that arrives with no events (the NEU-1212 fallback) is filed under each group its
    `event_types` fall in, and shows no JustWatch credit, since it names no service.
- **`components/film/labels.ts`.** The group labels and notes, In the news included: it is a string
  literal in four components today. `NOT_YET_REPORTED_LABEL`, `UPDATE_TYPE_LABELS`,
  `ENTITY_UPDATE_TYPE_LABELS` and `SECTION_SPLIT_EXPLAINER` go. `EVENT_TYPE_LABELS` stays.
- **One component draws a group's heading and note**, at the heading level its caller names: h3 on
  All updates, h4 on My feed, film pages and entity pages. `UpdateTypeGroups.tsx` goes, and its h4
  and h5 headings with it. The note is a paragraph, not part of the heading.
- **`EventTimeline.tsx` and `lib/entity-activity.ts`** sort a day's unreported cards into groups with
  the same map. Cards keep the order they arrive in.
- **`GlobalFeed.tsx`, `TimelinePage.tsx`, `EventTimeline.tsx`, `EntityActivity.tsx`** drop the help
  paragraph.

### Digest

- **`app/services/digest_sender.py`.** The same list, map, labels and notes. They replace
  `FILM_UPDATE_TYPES`, `ENTITY_UPDATE_TYPES`, both maps and `NOT_YET_REPORTED_LABEL`.
  `DigestUpdateType` goes: a block holds groups, and a group holds rows. `group_blocks` splits a
  block's lines by group **before** `group_rows`, so daily and weekly rows form inside a group.
  `day_posters` follows.
- **`templates/digest/body.html` and `body.txt`.** The note goes under the group heading. The h6 and
  the `-- type --` lines go.
- Subject, preheader, lead film and slate do not change. Already queued rows need nothing, because
  the layout is worked out when the mail is sent.

### Keeping the two in step (UX-3)

Each side's tests hold the whole table in D-1 as a literal: order, labels, notes, and the group of
each type. `labels.test.ts` already does this for the beat labels. Both literals carry a comment
naming the other file. A test that reads the other side's file was considered, but the frontend
container mounts only `frontend/`, and CI skips the Python job on a frontend-only change.

### Comments and documents

Docblocks that name Not yet reported or update types need correcting: in the files above, and in
`EventCard.tsx`, `FeedDayCard.tsx`, `EntityRow.tsx`, `FeedDayGroups.tsx`, `TimelineDayGroups.tsx`,
`SectionHeading.tsx`, `public/dto.py` and `public/service.py`.

Written with this spec, to land in the same PR:

- `CONTEXT.md`: **Update group** and **Trust note** replace **Not yet reported**, **Demotion** and
  **Update type**, and the entries that used those terms are updated.
- ADR-0014's amendment.
- A revision note in `bl-not-yet-reported-by-type-project-spec.md`, and the NEU-3082 row in the
  project spec.

### Deploys land in either order (UX-6)

The site regroups what the API already sends. Until both halves are out, the mail and the page have
different headings for a few minutes.

## Acceptance criteria

| # | Criterion | Verified by |
|---|---|---|
| 1 | Every type in D-1 lands in its group, a reported one in In the news, and an unknown one in Other updates, last | `feed-groups.test.ts`, `test_digest_ranking.py` |
| 2 | The site and the digest have the same groups, order, labels and notes | the literals in `labels.test.ts` and `test_digest_ranking.py` |
| 3 | A film with a date change and a wrap on one day has one row with both lines. With a casting too, it has a row in each group. Films keep film order | `feed-groups.test.ts`, `FeedDayGroups` tests, `test_film_order.py` |
| 4 | A `now_available` update is under Film updates with "From TMDB" and no "not verified", and its row credits JustWatch. A casting is under Cast and crew changes with "Listed on TMDB, not verified" | component tests for All updates, My feed and the film page; `test_digest_template.py`, HTML and text |
| 5 | In My feed and the digest, a followed person's role and cancellation are under two groups. A followed studio's change is under Studio and franchise changes | `TimelineDayGroups.test.tsx`, `test_digest_sender.py` |
| 6 | A person, studio or franchise page shows the same groups | `EntityActivity.test.tsx`, `entity-activity.test.ts` |
| 7 | Type labels and the `unconfirmed` badge appear only where D-6 says | component tests, `test_digest_template.py` |
| 8 | Posters follow the new reading order on the site and in the mail | `FeedDayPosters.test.tsx`, `test_digest_ranking.py` |
| 9 | Nothing readers see says "Not yet reported", and the help paragraph is gone, My feed's loading state included | component tests, and the production check |
| 10 | Headings step down one level at a time on every page | component tests by heading level |

**Production checks, right after deploy:**

1. On `/feed`, each heading of the newest day matches the types that
   `https://api.backlotter.com/feed/grouped?limit=1` returns, in D-1's order, each with its note. The
   browser console shows no hydration warning.
2. Find the newest `now_available` update in `/feed/grouped?limit=10`. It is under Film updates on
   `/feed`, with the JustWatch credit on its row. There were 47 in the 30 days measured.
3. The HTML of `/feed`, a film page with updates, a person page and a studio page does not contain
   "Not yet reported" or "no outlet has reported yet". The entity-page cache key includes the build,
   so there is no hour to wait.
4. My feed, signed in, shows the groups inside its blocks.
5. The admin digest preview shows the same groups and notes, daily and weekly, HTML and text. If no
   user has queued rows at that moment, the tests stand in (UX-7).

Nothing here waits for a scheduled run or for TMDB to change, so there is no validation ticket.

## Out of scope

- How many films show, "Show more", counts, and how a joined row reads (NEU-3084). **For that
  ticket:** one row per film per group ships here, with each change still on its own line.
- Info buttons and the sentence under Follow (NEU-3086).
- The flat list on film and entity pages (NEU-3085). **For that ticket:** the source wording is
  D-1's notes, and each row carries its own.
- The line about following an actor (NEU-3087).
- Wording of update text, and text sizes (NEU-3088).

## Known limits

- **Scanning for one kind of change gets harder.** "What dates moved today?" now means reading Film
  updates. Accepted in exchange for one row per film.
- **"From TMDB" says where a fact came from, not that it is right.** TMDB dates can be wrong too.
