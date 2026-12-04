# backlotter: Undated Film Discovery — Project Spec (design of record)

- **Date:** 2026-08-10
- **Status:** Approved (design of record; supersedes the open questions in NEU-285)
- **Components:** `upcoming-movies-backend` (ingest, link, news, public) · `upcoming-movies-frontend` (film page, feed, search)
- **Linear:** project *backlotter: Undated Film Discovery*. Spike NEU-285 · pre-flight chore NEU-970
- **Base branch (both repos):** `release/v0.3.0`
- **Builds on:** [prerelease ingestion filter](2026-06-19-prerelease-ingestion-filter-design.md) ·
  [ingestion cadence](2026-06-20-ingestion-cadence-recency-architecture-design.md) ·
  [entity-linking candidate retrieval](2026-08-06-entity-linking-candidate-retrieval-design.md)
- **ADRs written with this spec:** backend `docs/adr/0013`, `0014`, `0015`; amends `0002`

## 1. What this is

Today a film enters the tracker only once it carries a **future release date**. TMDB's
`/discover/movie` enumerates by `primary_release_date`, and a date-range filter cannot match a
film that has no date — so just-announced and in-development projects are structurally
invisible. The prerelease spec accepted that boundary and named the gap **Path B**.

This project closes Path B: it discovers and admits films *before they have a release date*, and
it gives those films something to show once admitted.

### 1.1 Why it is worth doing, in one number

NEU-970 hand-classified 60 production-trade `no-match` stories. About **20% were production news
about films with no TMDB release date** — roughly **71/week**, against the **~41/week** currently
linked from those same outlets.

So the project has an unusually crisp thesis: **it exists to rescue ~71 stories/week that
currently die at `no-candidates`**, and the price is a candidate-retrieval set that collides
more. That is a measurable trade, and §7 states how it is measured.

### 1.2 What it is *not*

Story supply is **fixed**. Google News is paused (ADR-0001, `NEWS_GOOGLE_ENABLED` default
`false`), so the corpus is 8 curated trade feeds — a cost that does not scale with catalog size.
Admitting 5–20× more films brings in **no additional stories**. It only changes which stories
find a film to attach to, and how crowded the candidate set is when they try.

A direct consequence: **most newly-admitted undated films will have zero stories, forever.** The
trades write about the notable ones. Today only **117 of 1,435 films (8%)** have any linked
story at all. Admitting thousands more without doing anything else would make that ratio far
worse. That is why §5 (catalog-sourced events) is not an optional extra — it is the deliverable
that makes an admitted film worth having admitted.

## 2. Baseline measurements

Taken 2026-08-10 against the dev catalog (refreshed from prod).

| Measure | Value |
|---|---|
| `catalog.film` rows | 1,435 (**1** undated) |
| Films with ≥1 linked story | 117 (8%) |
| Films with ≥1 event | 123 |
| Status mix | In Production 652 · Post Production 639 · Planned 134 · Rumored 10 |
| Popularity p10 / p50 / p90 | 1.22 / 1.78 / 3.82 |
| `original_language = 'en'` | 557 (39%) |
| `catalog.person` | 26,844 |
| Distinct directors | 1,446 |
| Distinct writers (`Writer`/`Screenplay`) | 1,745 |
| Distinct top-5 billed cast | 5,299 |
| Distinct producers | 2,191 |
| Distinct production companies | 2,104 (144 with ≥3 films) |
| TMDB rate limit (configured) | 40 req / 10 s → ~4 req/s |

Two of these bound the design. The catalog **sits on the 1.0 discover popularity floor**
(p10 = 1.22), so undated films — which are far below it — cannot be reached or filtered by
popularity at all. And the catalog is **already 61% non-English with no language filter
anywhere in ingest**, which is why §4.3 declines to add one here.

## 3. Discovery: entity-scoped enumeration

### 3.1 Decision

Films are discovered by **walking the credits of people we already track**. The
`/movie/changes` feed is rejected outright — see [ADR-0013](../adr/0013-entity-scoped-enumeration-over-the-changes-feed.md).

The two facts that decide it:

- **`/movie/changes` returns `{id, adult}` and nothing else.** There is no pre-filter; every
  changed id costs a full `/movie/{id}` details fetch before it can be judged. Cost is
  proportional to *TMDB's* churn, which we do not control and which is overwhelmingly
  back-catalog metadata edits.
- **`/person/{id}/movie_credits` is one request and returns a whole filmography**, undated
  entries included. Cost is proportional to *our own* catalog, and the entities we track *are*
  the relevance prior.

### 3.2 The seed set

A **seed person** is anyone holding a seed-grade credit — **director**, **writer**
(`Writer`/`Screenplay`), or **top-5 billed cast** — on an active, non-dormant film.

| Seed grade | Distinct people |
|---|---|
| Directors | 1,446 |
| Writers | 1,745 |
| Top-5 billed cast | 5,299 |
| **Distinct union** | **7,519** (~31 min at 4 req/s) |

**Producers are excluded.** 2,191 more people whose attachment is the weakest of the four — an
EP credit travels far and says little about whether a project is real.

**Companies are excluded**, and rejected rather than deferred. There is no undated-only discover
filter, so company enumeration means paging a company's entire filmography with the date bounds
dropped, sorted by popularity, while the undated films we want sit at the bottom. For an indie
that is one page; for Universal it is 100+ pages of released back catalog. The cost concentrates
precisely on the majors, whose slate entries ("Untitled Event Film") are also the least
informative. Their projects are reached through their directors and stars anyway.

### 3.3 The seed set is self-expanding, and dormancy governs it

Admitting a film adds its credits to the catalog, so its director, writers and top-5 cast become
seed people on the next sweep — which finds more films, whose credits become seeds. 7,519 is
today's number, not a steady state, and sweep runtime is linear in it.

**Seeds derive only from active, non-dormant films** (§4.4). A film that turns out to be real
stays active and its people legitimately earn their place; a film that goes nowhere goes dormant,
its credits drop out of the seed query, and the sweep contracts. Cost tracks the size of the
*live* slate rather than the cumulative history of everything we ever looked at.

> **Named risk.** Dormancy is now load-bearing for **three** independent cost curves —
> the retrieval index, the per-film query list, and the seed set. If the tuned dormancy
> window comes back very large, all three grow together. The tuning ticket's acceptance
> criteria must check all three, not just retrieval.

### 3.4 Reflexivity, accepted

Entity tracking can only find films adjacent to what we already track. A debut director's first
project at a company we have never seen is invisible to it. Accepted as a v1 boundary, and a
better one than ingesting everything TMDB touched and hoping the relevance bar holds.

## 4. Admission, refresh, and dormancy

### 4.1 The admission bar

An undated film is admitted iff:

1. `status ∉ {Released, Canceled}` — reuse `ingest/tmdb/filters.py::classify_skip` unchanged; **and**
2. the seed person's role **on the candidate film** is itself seed-grade (director, writer, or
   top-5 billed). Without this, a "Special Thanks" credit drags in someone's short film; **and**
3. the film clears the **corroboration threshold** — the number of distinct seed-grade
   attachments required. **This constant is set from the probe, not guessed** (§4.3).

Popularity is not a lever here: undated films sit far below the 1.0 floor by definition.

### 4.2 The corroboration tension

One director attachment is the earliest and most valuable signal we can get. It is also what a
speculative TMDB entry looks like. Requiring ≥2 seed-grade attachments is a strong vaporware
filter that costs exactly the earliest signal the product sells. The threshold is therefore
config-driven and resolved by measurement, in the manner NEU-1001 resolved retrieval's T and K.

### 4.3 Probe-then-tune

The first ticket of M1 is a **read-only probe**: run the full 7,519-person sweep against live
TMDB, write nothing, and report the distribution of undated candidates by seed-attachment count,
status, original language, and seed role. A later tuning ticket sets the constants from that
table, exactly as the prerelease spec's popularity-floor table set the 1.0 floor.

Constants owned by the tuning ticket:

| Constant | Governs |
|---|---|
| Corroboration threshold | how many seed-grade attachments admit a film |
| Dormancy window **N** | how long quiescence lasts before dormancy |
| Dormant refresh cadence | how often a dormant film is still re-fetched |
| Retrieval **T** and **K** | the retune the expansion forces (§7.2) |

**No language or country bar.** The catalog is already 61% non-English with no filter; adding
one only for undated films would be incoherent policy. If we want a language bar it is a
separate decision applying to the whole roster.

#### Measured, 2026-08-11 — the corroboration threshold

The probe (`scripts/probe_undated_candidates.py`) was run against a prod snapshot taken minutes
before `SWEEP_ADMIT_DIRECTORS` was flipped, so this is the pre-expansion distribution and it
cannot be retaken. **7,180 seed people** (not 7,519 — the seed set moves with the catalog) →
4,540 distinct undated candidates → **3,250** after the status filter. 49 minutes, 0.5% of
person fetches failed. Rows: `docs/measurements/2026-08-11-undated-probe-pre-directors-flip.csv`.

**639 candidates (19.7%) were director-reached** — the population the first tranche admits.

| T | director-reached | Rumored | Planned | In Production | Post Production |
|---|---|---|---|---|---|
| ≥1 | **639** | 19.4% | 46.5% | 21.4% | 12.7% |
| ≥2 | 255 | **19.6%** | 39.2% | 24.7% | 16.5% |
| ≥3 | 87 | 13.8% | 32.2% | 28.7% | 25.3% |

**The threshold stays at 1**, and §4.2's tension resolves against the vaporware reading. Raising
it to 2 cuts the tranche by 60% while the `Rumored` share — the only available signature of a
speculative entry — does not move at all: 19.4% → 19.6%. Of the 384 films T=2 removes, 19.3% are
`Rumored`, indistinguishable from the base rate. It does not select against vaporware; it selects
against being early, which is the signal the product sells. The cost is explicit: **113 of those
384 (29.5%) are `In Production` or `Post Production`** — demonstrably real films discarded to
remove 74 `Rumored` ones. Only at T≥3 does the `Rumored` share fall, on a tranche of 87.

Two secondary results. Director-reached candidates are **better corroborated than the pool at
large** (39.9% carry ≥2 attachments vs 28.8% overall), so §7.4's ramp order opened the
highest-signal grade first. And **72% of all candidates are cast-only** against 6.7%
director-only — directors is the conservative step; the cast tranche is the one that moves the
numbers.

**Caveat.** Status is a *proxy* for "was it real", not the ground truth §4.3 asks for. The
dormancy-based figure — what fraction of admitted films subsequently went quiet — requires the
tranche to have been live for months. This settles the threshold provisionally; **N and the
dormant refresh cadence remain unmeasured.**

#### Measured, 2026-08-11 — the first post-flip sweep

The sweep run immediately after the flip reproduced the forecast exactly — 7,180 seeds, 4,540
candidates, 639 admitted, identical skip counts — which is the check that matters: the probe and
the sweep share `upmovies.ingest.sweep.seeds`, so the probe measures what the sweep applies.

| | Before | After | Δ |
|---|---|---|---|
| `catalog.film` | 1,620 | 2,259 | **+39.4%** |
| Distinct seed people | 7,180 | 7,666 | **+6.8%** |

Runtime **51m50s**, of which the first ~30 minutes commit nothing: enumerate fetches all seed
filmographies before judging a single candidate.

The seed-set row is §3.3's feedback loop with a number on it: 639 admitted films returned 486 new
seed people, and with `SWEEP_DORMANCY_DAYS` at its 365-day placeholder **nothing contracts the set
for a year**. Each sweep therefore starts from a larger seed set than the last, and the next run's
floor is 7,666 person requests. Sizing the task timeout down toward the observed 52 minutes would
be a mistake for that reason alone.

### 4.4 Dormancy

A dated film **ages out by itself** — it releases, `release_date < today`, and it leaves the
active set. An undated film **never does**: `release_date IS NULL` is permanently active, and
TMDB almost never flips a dead project to `Canceled`. Without a rule, every undated film we ever
admit stays in the retrieval index and draws a per-film query in perpetuity, and the working set
increases monotonically forever.

An undated film goes **dormant** when, for N days, TMDB has recorded no semantic change to it
(no `catalog.film_field_change` row — the trigger's denylist already strips popularity and vote
churn, so this is a true signal) **and** no story has linked to it. Any subsequent change or
linked story **revives** it automatically, because the predicate is derived rather than sticky.
(In practice only a change does: see the 2026-12-03 measurement below.)

Keyed on **quiescence**, not age: a film can be real and quiet for a year, and an age rule would
retire it wrongly.

Implemented in `catalog/queries.py::active_film_clause`, which gates **exactly two** consumers —
`link/retrieval/index.py` and `news/fetcher.py::_film_titles` — and **no public surface**. So
dormancy removes cost without removing content. See
[ADR-0015](../adr/0015-dormancy-governs-the-working-set.md). (`_film_titles` went with Google
News ingestion, NEU-2681; the second consumer today is the sweep's seed-person query.)

**Films are never deleted.** The prerelease spec is explicit that status filtering "is not a
pruning mechanism"; dormancy is a working-set rule, not a retention one. A dormant film keeps its
page and its events. If we announced it, we do not un-announce it.

#### Measured, 2026-12-03 — the dormancy window (NEU-1118)

Nothing has gone dormant in production, so this is a reconstruction on the NEU-1091 snapshot
(last run 2026-11-13; 9,762 films in play, 8,451 undated). The predicate is derived, so the
working set at any N can be computed, and four weeks of link verdicts (7,039 stories) replayed
against it. Full tables: `docs/measurements/2026-12-03-neu-1118-dormancy-window.md`.

| N (days) | Films indexed | Seed people | Cap saturation | Links lost, of 514 |
|---|---|---|---|---|
| 30 | 2,511 | 10,782 | 0.7% | 75 (14.6%) |
| 60 | 3,435 | 13,851 | 4.2% | 60 (11.7%) |
| 90 | 6,504 | 22,881 | 54.8% | 1 (0.2%) |
| **365** | **9,762** | **29,859** | **55.7%** | **0** |

**N stays at 365 and the dormant refresh cadence at 30**, both now held on a measurement and not
as placeholders.

- **The paragraph above overstates revival.** "Any subsequent change or linked story revives it"
  is true of the predicate, but a dormant film is out of the retrieval index and the classifier
  is only offered films from the index, so no story can link to it. A TMDB change, found by the
  reduced-cadence refresh, is the only way back.
- **So a short N costs stories as well as churn.** At N = 60 the replay loses 11.7% of all links
  and about 19% of those to undated films: the *Naruto* studio deal, *Smile 3* naming its
  director, the first casting on *Magic: The Gathering*. Most are the first story ever linked to
  a film admitted in August and announced two or three months later, which is §1's thesis
  working. The churn is real too: about 6% of the dormant pool a month is revived by a TMDB
  change, a poster upload as readily as a status change.
- **Quiescence stops being informative after about 45 days.** 0.75% of films quiet for 45 days
  get a story in the next 30, and 0.78% to 0.98% of films quiet for 60, depending on whether a
  film market that fell in the window is counted. Past that point N does not separate projects
  that will be written about from ones that will not; it sets how many equally likely ones are
  out of reach.
- **The 90-day row is the horizon, not a safe value.** The largest cohort was 94 days old on the
  snapshot, so N = 90 had four days in which to cost anything.
- **§3.3's named risk is now two curves.** The per-film query list went with Google News
  ingestion (NEU-2681, ADR-0032). The seed set stopped growing without dormancy, at about 30,000.
- **The cadence is the small lever.** Of 93 links a 60-day window puts at risk, 67 had no TMDB
  change before them for any cadence to find. If N is ever shortened, the cadence should be
  measured again with it.
- **Only one side of the trade is measured.** What 55.7% saturation costs in links today is
  unknown, so a short N might gain links at the cap as well as lose them to dormancy.

**This expires.** The first films cross 365 days on 2027-08-11, and if the measured rate held for
a year about half the August cohort would leave the index that week by default. Re-run both
measurement files as the cohort ages and decide again before then. What stops a 45-to-60-day
window, which the saturation figures ask for, is that one N serves retrieval, where dormancy
costs a story, and the sweep, where it costs a late detection.

### 4.5 Refresh is scoped by reachability, not datedness

Two holes that a naive "refresh the undated films" rule leaves open:

**The promotion gap.** An admitted undated film has popularity below the 1.0 discover floor.
When it finally gets a release date it is no longer undated, so it leaves an undated-scoped
refresh — and it is still below the floor, and `_discover_candidate_ids` stops paging the moment
it hits a film below the floor, so discover never reaches it either. **Nothing would refresh
it.** Its metadata freezes at the moment it got a date, its status never advances, and no further
catalog-sourced events can ever fire for it.

**The dormancy deadlock.** Detecting the change that revives a dormant film *requires refreshing
it*. If dormancy also stopped the refresh it would be a one-way door with no handle on the other
side.

Therefore:

- The refresh phase covers **every active film that discover did not touch**, identified by
  `film.updated_at` predating the last `tmdb` run. (`upsert.py` sets
  `update_set["updated_at"] = func.now()` on every upsert, so this is reliable.) No popularity
  reasoning, no undated/dated branch, and it self-corrects if the discover floor moves.
- **Dormant films stay on a reduced-cadence refresh.** Dormancy stops the per-story costs — the
  retrieval index and per-film queries, where the money is — not the one request that keeps
  revival possible.

Honest cost: the refresh set never shrinks to zero, so the sweep's floor cost grows slowly and
permanently with everything ever admitted. Dormant means *quieter*, not *free*.

## 5. Catalog-sourced events

### 5.1 Why

ADR-0002 made TMDB the source of truth for release dates and demoted the story to "the trigger
and the colour". It did so on a premise **this project deletes**:

> **Every tracked film already has a release date.** … `film.release_date IS NULL` is effectively
> never true for a tracked film. Condition "no date yet" is a near-empty set; **"the date changed"
> is the whole game.**

After this expansion "no date yet" is the *majority* set. ADR-0002's unified null→date rule
survives intact, but the reasoning that justified *requiring a story trigger* does not. Combined
with §1.2 — most admitted films will never get a story — the conclusion is that catalog changes
must be able to create events on their own. See
[ADR-0014](../adr/0014-catalog-sourced-events.md).

### 5.2 Triggers

| Trigger | Infrastructure |
|---|---|
| A **displayable** release date set or moved | **new build** — `catalog.film_release_date` is delete-and-rebuild with no history |
| `status` Planned→In Production, etc. | **free** — `film_field_change` trigger records it; `status` is not in the denylist |
| Director / writer / cast attached | **new build** — `catalog.film_credit` is delete-and-rebuild with no history |

Two of the three need a change-history table analogous to `film_field_change`.

> **Corrected 2026-08-11 (NEU-1121).** This table used to read `release_date null→date, or
> moved | **free** — film_field_change trigger already records it`, and that one word was a
> defect. The trigger records `catalog.film.release_date`, TMDB's **primary** date: the
> earliest release in *any* country of *any* type, premiere and digital included. The film
> page lists **US-or-origin theatrical** dates only (§5.4), so the card routinely named a date
> the page never showed — on the first post-flip sweep, 21 of 56 release-date events were for
> films whose page displays no release date at all, and *Avengers: Secret Wars* carried a page
> reading "Wide, Dec 17 2027" beside a card reading "moved to 15 September 2027".
>
> The subject of a release-date event is now a displayable row, which needs its own history
> for exactly the reason credits do — the rebuild destroys the old side. `film.release_date`
> keeps one surface, the year parenthetical after the title, and raises no events at all.
> Details in `docs/specs/NEU-1121-release-date-events-match-the-page.md`.

### 5.3 First observation is a baseline, never an event

**A hard rule, stated here rather than left to fall out of an implementation detail.**

`film_field_change` is a `BEFORE UPDATE` trigger, so inserts produce no history — admitting 3,000
films fires zero status events. That protection is an *accident* of how that trigger happens
to be written, and accidents do not survive a rewrite. Both rewrites have now happened: the
credit history (NEU-1082) and the release-date history (NEU-1121) each earn the rule back
explicitly, keyed on a durable `*_observed_at` marker rather than on the rows being absent.

The credit-change history is being specified from scratch. Specified naively, the first time we
observe a newly-admitted film's credits, every director/writer/cast row looks like a brand-new
attachment: 3,000 films would produce tens of thousands of false "attached to direct" events on
day one — and it would be the first thing the expansion ever shipped to users.

So: **a film's credits are recorded on admission with no events emitted. Only subsequent diffs
produce attachment events.**

#### Measured, 2026-12-03 — the rule held, and the event window with it (NEU-1123)

NEU-1123 was filed on the day of the first sweep, which carded 77 events at once, to ask whether
the 7-day window the carding phases read (`SWEEP_EVENT_LOOKBACK_DAYS`) was the right first-run
guard, on the expectation that every tranche flip would re-run that day against a bigger
catalog. Measured on the NEU-1091 snapshot (last run 2026-11-13; 95 feed days, 4,365
catalog-sourced events). Full tables:
`docs/measurements/2026-12-03-neu-1123-event-lookback-window.md`.

| Day | Films admitted | Catalog-sourced events on them that day | … within a week |
|---|---|---|---|
| 2026-08-11 (directors) | 701 | 0 | 14 |
| 2026-08-15 (cast) | 2,867 | 0 | 62 |
| 2026-08-16 (cast) | 1,958 | 0 | 33 |

**The window stays at 7. No daily ceiling is added to the feed, and whether the Not yet reported
section is too long is sized here, not decided.**

- **A tranche flip cards nothing**, which is this section's rule doing its job. The 2026-08-11
  day came from the 1,620 films already in the catalog, whose status history went back 37 days:
  the window let 16 backlog events through where no floor would have let through 46.
- **A backlog day needs a carder that reads history older than itself.** That is
  `film_field_change` and nothing else, since every other history table shipped with its
  carder and started empty. Three carders have opened that way, on two days: status on
  2026-08-11, and cancellations (4 events) and franchises (3) on 2026-09-24. The availability
  phase's first day, 44 films, was larger than either, and it does not read this window.
- **The window became the queue for the quarantine and the forward-dwell gate** after this spec
  was written (NEU-1368, NEU-1205): held changes card on the fourth daily pass, every day. The
  boot refuses a window under 5 days at a 72-hour quarantine. In the seven weeks the hold has
  applied to everything, 5 days would have lost 10 settled events of 2,534, nine of them studio
  or franchise removals. At 7 a held change has four passes to card on, so carding can fail
  three days running before one is lost; at 5 it has two. No sweep day has been missed, so that
  slack has not been used.
- **The ordinary day is the tall one now.** Since the studio carder's first cards on 2026-09-28
  a median feed day has 48 rows in Not yet reported against 6 In the news, and the tallest in the
  record has 84. That is one day of changes on 12,681 films, which the window does not set.
  Sectioning (NEU-1136) keeps the news first. The section is shown expanded (NEU-1467), a
  decision that did not weigh its length and predates the studio carder.

Revisit the window if the quarantine is raised, since at 7 days a 96-hour quarantine leaves a
held change three passes and a 120-hour one two, or when a new carder is pointed at a
`film_field_change` field that already has history.

### 5.4 Presentation

`EventOut.summary` is a required `str` and every read path joins `EventSummary` — so **an event
with no summary row is invisible everywhere** (feed, film page, sitemap). A catalog-sourced event
must therefore write a real `EventSummary` row.

- **Deterministic body**, written by the event-creating stage rather than the summarizer
  ("Release date set to 14 Aug 2026", "Denis Villeneuve attached to direct"). No stories to
  summarize, and no opportunity to fabricate.
- **`model` is a sentinel** (e.g. `"deterministic"`), never a real model id, so the LLM cost
  tables are not polluted with rows that made no call. `prompt_version` carries the template
  version so wording changes stay traceable.
- **Attribution reads "via TMDB"** where outlets would show. An empty sources array with no
  explanation reads as a bug; unattributed text on a site whose credibility rests on sourcing is
  worse.
- **Confidence is marked below a trade-sourced beat.** TMDB is community-edited; a credit added
  by an anonymous editor is not a studio announcement.
- **Trade stories cluster onto it** as normal — the cluster stage's attach path already exists,
  and a catalog-sourced event is just another attach target. Once a story attaches, the LLM
  summary **supersedes** the deterministic one and real sources appear. The card upgrades in
  place, because `EventSummary` is keyed on the event.

Rejected: adding catalog events to `HIDDEN_EVENT_TYPES` and surfacing them only once a story
corroborates. Safer, but it leaves the pages empty and builds the machinery for nothing.

### 5.5 SEO is already handled

`get_sitemap_films` inner-joins `Event`→`EventSummary` under `visible_events()`, so a film with no
summarized event never enters the sitemap. Adding thousands of pages carries no thin-content risk
by construction — and catalog-sourced events, having summary rows, enter it legitimately.

## 6. Where the sweep runs

### 6.1 Placement

**Its own `ingest_run.kind` and its own Coolify schedule slot, roughly two hours before the daily
pipeline.** Not a stage in `run_daily`.

- `run_daily` is **fail-fast**: a TMDB hiccup during a ~45-minute sweep would abort feeds, link
  *and* synthesize for the day.
- The sweep's natural cadence is not obviously the pipeline's.
- A separate kind gives it its own row on `/admin/runs` instead of hiding inside the tmdb stage's
  counters.

`ingest_run.kind` carries a CHECK constraint (`'tmdb','feeds','link','synthesize'`); widening it
needs a migration.

Running ~2h ahead means newly admitted films are in the retrieval index for that day's link pass.

### 6.2 Two phases, both required

1. **Enumerate** — walk the seed people's credits, find undated films, admit those clearing the bar.
2. **Refresh** — re-fetch every active film discover did not touch (§4.5).

Phase 2 is not optional. Undated films are outside the discover window, so the `tmdb` stage never
touches them again after admission; no refetch means no upsert, no upsert means no
`film_field_change` row, and **the entire catalog-sourced-event feature silently produces
nothing** — the director attachment we built this to catch would never be seen.

### 6.3 Cost envelope

Assuming the probe finds ~3,000 admitted undated films:

| Phase | Requests | Time @ 4/s |
|---|---|---|
| Enumerate (7,519 people) | 7,519 | ~31 min |
| Refresh (~3,000 films) | ~3,000 | ~13 min |
| Admit new (details fetch) | probe-dependent | — |
| **Total** | ~10,500+ | **~45 min** |

Full sweep, daily, with a configurable throttle so it can be reduced to a rotating fraction if
TMDB pushes back. Rotating by default would add up to a week of latency to precisely the early
signal the product sells.

## 7. Acceptance, guardrails, reversibility

### 7.1 Accept on

Weekly linked stories from trade outlets rising materially from **~41/week** by the **~71/week**
NEU-970 found rescuable (so toward ~112/week; an earlier wording of this line called 71 the
ceiling), **without** a drop in link-stage precision — measured by the same hand-classified
sampling method NEU-970 used.

**NEU-970 is a hard blocker on the sweep going live**, not a parallel chore: it collects the
pre-expansion baseline, and without it the post-expansion comparison has nothing to compare
against. Its three numbers to re-measure are 67.7% of (film, day) pairs carrying exactly one
linked story; 164 of 199 events spanning zero days; ~1 user-visible clustering defect in six
weeks.

#### Measured, 2026-12-02 — the acceptance measurement (NEU-1091)

Taken over 2026-08-15 → 2026-11-13, the 13 weeks after the cast tranche opened, by NEU-970's
method (reproduced against its own baseline first). Full note:
[`measurements/2026-12-02-neu-1091-post-expansion-remeasurement.md`](../measurements/2026-12-02-neu-1091-post-expansion-remeasurement.md).

| Measure | Baseline | Post-expansion |
|---|---|---|
| Production-trade stories linked per week | ~41 | **106.2** |
| Link precision, 60 sampled links | 59 about the film | **58** about the film |
| (film, day) pairs with exactly one linked story | 67.7% | **77.6%** |
| Events spanning zero days | 164 of 199 | **909 of 1,050** |
| Split beats | ~1 in six weeks | **1 confirmed, 1 probable in 13 weeks** |
| Split beats and over-merges together | ≈5 per six weeks | **≈16 per six weeks** |

The lift is there and sampled precision did not move. 60.6 stories a week link to a film that was
undated when the story ran, between about 63% and 85% of what NEU-970 found rescuable, depending
on how that is estimated. ~41 was also an average over a rising series: with every trade feed
live (from 2026-07-13) the baseline ran at 57.7 a week.

On clustering, NEU-970's three numbers held, but its defect search finds only split beats. Read by
hand, casting events over-merge: a later signing is recorded inside the film's earlier casting
event (27 of them, and 4 of the baseline's 17). Counting both kinds, the rate per visible story
event is flat (5.7% → 6.0%) and the count has about tripled with the volume. It does not re-open
the clustering project: decided 2026-12-02 and recorded as an amendment to ADR-0004, whose trigger
is a rising rate.

It also found two things §7.1 does not ask about: retrieval-cap saturation at ~56% since the cast
tranche, a soft breach on every link run (§7.2), and 82% of long-admitted undated films with no
signal since admission while N = 365 keeps them all in the working set (§4.4).

### 7.2 Guard on

`link/retrieval/health.py`'s existing two-tier guard (ADR-0010). Cap saturation at K=25 is 0.1%
today and the candidate-retrieval spec already names it "the number to watch as the undated-film
expansion lands", projecting **p90 ~45 candidates at 5×** and **~180 at 20×** — K=25 saturates.
**The T/K retune is a ticket in this project**, not a follow-on.

#### Measured, 2026-12-04 — the fourth T/K pass (NEU-2742)

The cast tranche kept the soft tier breached on every link run: ~60% of stories saturated at
K=47 against a 5% warn rate. Taken against a prod copy refreshed 2026-12-04 (9,765 active films,
3.6x the 2,695 NEU-1135 tuned on). Production was confirmed running the code defaults by
replaying its saturation (60.2% grid, 59.5–60.4% recorded). Full notes:
[`measurements/2026-12-04-neu-2742-retrieval-tuning-21d.md`](../measurements/2026-12-04-neu-2742-retrieval-tuning-21d.md)
and its 45-day confirmation.

| Constant | Was | Now | Basis |
|---|---|---|---|
| T | 0.5 | **0.5** | T=0.6 drops every pick scoring the 0.5 floor, the placeholder titles this project admits |
| K | 47 | **119** | Deepest roster-era pick, rank 115 in both windows, plus the named margin of 4 |
| Saturation warn rate | 0.05 | **0.18** | Floor at K=119 is 6.7%; 0.18 restores the ~2.7x margin |
| Zero-candidate ceiling | 0.10 | **0.10** | Held, though no T now trips it (T=0.6 gives 2.3%); a follow-up |

**Saturation was costing links, but few, and always placeholder titles.** Every link since the
2026-08-08 cutover was authored by retrieval, so recall was measured on roster-era picks against
today's index: K=47 loses 1 of 116 (21 days) and 1 of 191 (45 days), *Untitled Daniels Event
Film*, which fell from rank 43 to 115 as the catalog grew. On current traffic, 5 of the last 21
days' 410 links now rank past 47, all *Untitled James Bond Film*. The cause is the tie-break:
candidates at the 0.5 floor are ordered by title, so "Untitled …" sinks to the bottom of every
collision set. 540 films carry such a title, 527 of them undated.

K=119 costs +46% candidates per story (40.92 → 59.75), about +1,400 link input tokens a story
(+42%) and +$0.22 a week on DeepSeek-V4-Flash.

**Merging ships neither value.** Coolify holds UI entries for these variables, and those reach
the container, not the code defaults or the compose seeds: K=119 and 0.18 land only when both
resources' Coolify UIs (API and `backlotter-worker`) are changed and `printenv` confirms them
(`AGENTS.md`, *Deploy checklist for tuned constants*). The live reading this ticket waits on is
a week of `ingest.run_retrieval_health` under 18% after that, expected near 6.7%.

#### Measured, 2026-12-04 — placeholder titles first, K back to 47 (NEU-2779)

NEU-2742 traced every deep pick to the tie-break: candidates at the 0.5 floor were ordered by
title, so "Untitled …" sank to the bottom of every floor tie. NEU-2779 ranks placeholder
titles first among tied scores, and re-derives K under that order on the same prod copy and
windows. Full note:
[`measurements/2026-12-04-neu-2779-placeholder-tie-break.md`](../measurements/2026-12-04-neu-2779-placeholder-tie-break.md).

| Constant | Was | Now | Basis |
|---|---|---|---|
| T | 0.5 | **0.5** | Unchanged |
| K | 119 | **47** | Deepest pick in any of the four windows, rank 43 (*Ocean's Fourteen*, current traffic), plus 4 |
| Saturation warn rate | 0.18 | **0.75** | Saturation at K=47 is 59.8–63.9% by design; the tier is now a drift alarm above it |
| Zero-candidate ceiling | 0.10 | **0.10** | Unchanged |

**No placeholder pick now ranks past 21.** *Untitled Daniels Event Film* moves from rank 115
to 21, and the *Untitled James Bond Film* links from 49–108 to 14 or better. The roster-era
picks alone would allow K=25, but that loses 4 of the last 45 days' 834 links, all real titles
that lose the alphabet at the floor. K=47 loses none in any window, and cuts mean candidates
per story from 59.8 to 40.9 (−31%), about −30% link input.

**Merging ships neither value**, as with NEU-2742: both resources' Coolify UIs (API and
`backlotter-worker`) hold K=119 and 0.18, and those entries reach the containers. The live
reading is a week of `ingest.run_retrieval_health` under 75% after they change, expected near
60%.

### 7.3 Reversibility

The sweep sits behind its own flag, in the manner of `NEWS_GOOGLE_ENABLED`. If precision
collapses we turn it off; dormancy then drains the working set naturally, without deleting
anything.

### 7.4 Ramp

Admission ramps by seed grade — **directors → writers → top-5 cast** — one ticket per tranche.
The retrieval-health guard gets to react to a 1,446-person expansion before a 7,519-person one;
the T/K retune gets real intermediate data instead of one cliff; and if precision collapses we
learn *which* seed grade caused it rather than staring at one undifferentiated jump.

## 8. Frontend

Public routes are exactly **feed (home), calendar, film, privacy, terms**. There is no browse
index; search is a box component. Surface area touched: **film page, feed, search results**. The
calendar is untouched — undated films have no dates to place.

- Where the year renders (`FilmHeader.tsx:33`, `SearchResultItem.tsx:28`, `FeedDayCard.tsx:14`)
  an undated film shows its **arc-stage label** — "Announced". `ARC_STAGE_LABELS` already exists
  in `labels.ts` and the backend already derives `announced` from `Planned`/`Rumored`. More
  informative than "TBA", and no new vocabulary.
- **Catalog-sourced event cards** render "via TMDB" in place of outlets (§5.4).
- **Search ordering unchanged.** `nulls_last(Film.release_date.desc())` appears to bury undated
  films, but the primary-title-match `case()` sorts *ahead* of it, so an exact title search still
  returns them first. The burying only affects partial matches, where a dated film is the better
  guess.
- **No new route.** The feed *is* the discovery surface, and it will populate with these films
  once catalog events land. An "In development" browse page is the natural follow-on project.

## 9. Out of v1

| Excluded | Why |
|---|---|
| TMDB `/movie/changes` feed | Rejected — ADR-0013 |
| Company-seeded enumeration | Rejected — §3.2 paging economics |
| Language / country bar | Whole-roster decision, not this project's — §4.3 |
| Un-pausing Google News / per-film queries | ADR-0001's trial stands |
| Region-aware release-date events | Already deferred by ADR-0002 (no history on `film_release_date`) |
| "In development" browse surface | Follow-on — §8 |
| Pruning or deleting films | Standing policy |
| Re-opening the clustering project | NEU-970's re-measurement decides it (ADR-0004) |
