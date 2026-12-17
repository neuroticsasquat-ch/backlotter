# bl: Self-Hosted Images — project spec

**Linear project:** [bl: Self-Hosted Images](https://linear.app/neuroticsasquatch/project/bl-self-hosted-images-9313fdad006b) (P-NEU-140) · initiative backlotter · team Neuroticsasquatch
**Repo:** `backlotter`
**Decisions recorded:** [ADR-0036](../adr/0036-we-serve-tmdb-images-from-our-own-host-and-let-every-copy-expire.md). Glossary: **image host**, **stored image**, **image coverage** (`CONTEXT.md` → *Images*).
**Written:** 2026-12-17, from a design interview the same day.
**Verified against:** `main` @ 7ac679c.

## 1. Purpose

Every poster, person photo and studio logo loads from `image.tmdb.org`. If that host is slow, down
or blocks us, the site's images go with it. This project serves them from an image host we run.

**Goals**

- No page on backlotter.com loads an image from `image.tmdb.org`, `og:image` included.
- New digest mail uses the image host too.
- In a TMDB outage, only images added to the catalog since the last job run are missing.
- Every copy is gone within TMDB's 6-month limit.

## 2. Scope

**In:** the image host, the job that keeps it filled, the switch of the site and the digest to it,
and the runbook for emptying it.

**Out**

- The TMDB API. The catalog still comes from it through `tmdb-proxy`.
- Links to themoviedb.org, and the TMDB attribution in the footer, which stays.
- Backdrops and watch-provider logos: both are in the catalog and no page renders them.
- New sizes, and any resizing or format conversion.
- Contacting TMDB about its terms (IM-4).
- Mail already sent, which keeps pointing at TMDB.

## 3. What exists today

- **Frontend:** `frontend/src/lib/poster.ts` builds every image URL as `{base}/{size}{path}`, from
  `env.tmdbImageBase` (`frontend/src/env.ts`): `VITE_TMDB_IMAGE_BASE`, or TMDB when unset.
- **Digest:** `digest_sender.poster_url` does the same from `settings.tmdb_image_base`
  (`TMDB_IMAGE_BASE`), set in `docker-compose.prod.yml` and `docker-compose.worker.yml`.
- **API:** returns raw TMDB paths (`/abc.jpg`). It does not change.

| Kind | Column | Sizes |
| --- | --- | --- |
| Film poster | `catalog.film.poster_path` | w92, w154 (mail only), w185, w342, w780 (`og:image`) |
| Person photo | `catalog.person.profile_path` | w92, w185 |
| Studio logo | `catalog.production_company.logo_path` | w92, w185 |
| Franchise poster | `catalog.collection.poster_path` | w92, w185, w342 |

**Estimated volume:** about 143,000 files and 3 GB, 4 to 5 GB at the high end. It rests on 13,339
films (local catalog, NEU-3064), the live sitemap's 128,391 people, 11,805 studios and 587
franchises, and 40 sampled pages per kind. With an image: films 26 of 40, people 14, studios 15,
franchises 26. All were `.jpg` or `.png`. Mean sizes: film w92 4.9 KB, w185 14.6, w342 40.5, w780
165; person w92 6.4, w185 14.8; logo w92 3.3, w185 9.0. w154 was assumed at 10 KB. Production was
not queried; the job's own summary gives the real count.

## 4. Decisions

**IM-1 — Everything is stored ahead of time.** The job covers every row in the four tables that has
an image path, at every size in §3. It is not limited to the sitemap's set, because search and
follows reach the whole catalog.

**IM-2 — An image we lack is fetched on the spot.** The image host gets it from TMDB, stores it and
returns it in one request. New films and people therefore never show a broken image while TMDB is up.

**IM-3 — Ages: 120 / 150 / 30 days.** The job renews a stored image at 120 days, an R2 lifecycle
rule deletes it at 150, and `Cache-Control` lets a browser keep it for 30: 180 at most, against
about 181 for the shortest 6 months.

**IM-4 — We build within TMDB's terms, without asking first.** Copies expire (IM-3), files are
stored unchanged, the attribution stays, and the bucket can be emptied (IM-12). The terms also bar
commercial use without an agreement, and use "in connection with" an AI-based application. Those
questions exist with or without this project, and belong with *bl: Subscription & Billing*.

**IM-5 — The site's Worker serves the image host.** `images.backlotter.com` is a second domain on
`upcoming-movies-frontend`. The Worker is on the Paid plan, so there is no daily request cap.

**IM-6 — The bucket is the only record.** The job lists the bucket and reads each file's last
modified time. There is no table.

**IM-7 — The job judges its own outcome** (§6.4). There is no soak.

**IM-8 — If our host breaks, we are alerted and roll back by hand.** Neither the browser nor the
image host sends a reader to TMDB.

**IM-9 — Switch first, fill after.** IM-2 makes the switch safe with an empty bucket.

**IM-10 — The switch is a code change.** The production defaults move in one PR that covers both
halves, so the rollback is a revert. A dashboard *Retry build* is not an option here: it reports
the branch name as the release, which turns the entity-page cache off.

**IM-11 — Replaced images are left to expire.** When TMDB swaps a poster, the catalog names the new
path, the job stops renewing the old one, and the bucket deletes it at 150 days. No code deletes.

**IM-12 — Emptying the bucket is a runbook.** Revert the switch, remove the Worker's image route,
then set the lifecycle rule to 1 day. Deletes are free on R2.

**IM-13 — Local development keeps using TMDB.** No bucket is needed to run the app.

## 5. The image host

### 5.1 Request

`GET` or `HEAD https://images.backlotter.com/{size}/{file}`, the shape TMDB uses after `/t/p`.

- `size` is one of `w92`, `w154`, `w185`, `w342`, `w780`.
- `file` matches `[A-Za-z0-9_-]+\.(jpg|png)`.
- Anything else on this hostname is a `404` that touches neither the bucket nor TMDB. Another method
  is a `405`. The hostname is checked first in `workers/app.ts`, so no page is ever served on it and
  no image is ever served on `backlotter.com`.
- The query string is ignored.

### 5.2 Answer

| Case | Answer |
| --- | --- |
| Stored | `200` from the bucket |
| Not stored, TMDB has it | fetch, store under `{size}/{file}` with its content type, `200` |
| Not stored, TMDB says `404` | `404`, `Cache-Control: public, max-age=300` |
| Not stored, any other failure, or an answer whose type is not `image/*` | `502`, `Cache-Control: no-store`, nothing stored |
| The bucket read or write fails | treated as not stored; the image is still returned if TMDB has it |

- A `200` carries `Cache-Control: public, max-age=2592000, immutable`, the content type, an `ETag`,
  `X-Content-Type-Options: nosniff`, and `X-Backlotter-Image: STORED | FETCHED`. A matching
  `If-None-Match` gets a `304`.
- The response does not wait for the write: it goes through `ctx.waitUntil`.
- `caches.default` is not used. Another layer would add another age to IM-3.
- An upstream or bucket failure is reported to Bugsink, fingerprinted `["image-host", <cause>,
  <status>]`, so an outage is a handful of issues rather than one per file. A TMDB `404` is not
  reported.

### 5.3 Shape

The logic is a module in `frontend/src/lib/`, free of Worker-only globals and handed its bucket and
`fetch`, as `lib/edge-cache.ts` is handed its cache, so it is tested with a `Map`-backed fake.
`cloudflare.config.ts` gains `IMAGES: bindings.r2(...)` and the second entry in `domains`. The
bucket is `backlotter-images`, and it must exist before the first deploy that binds it.

### 5.4 Bot challenges

`backlotter.com` pages answer some non-browser clients with a Cloudflare challenge. Mail clients and
social previews fetch images that way. After the deploy, request an image with `curl`. Add a WAF skip
rule for the hostname only if it is challenged.

## 6. The image job

### 6.1 Wiring

A ninth job, `python -m upmovies.pipeline_run images`, wired as `purge` was (NEU-2601): a mode, an
`ingest_run` kind with its migration, `HEALTHCHECK_IMAGES_URL`, and a row in
`orchestration/flows/deployments.py`. It makes no model call. Cron `0 12 * * *`, after `daily`,
timeout 7200 s.

### 6.2 Settings

| Setting | Default | Meaning |
| --- | --- | --- |
| `IMAGES_BUCKET` | `backlotter-images` | |
| `IMAGES_S3_ENDPOINT`, `IMAGES_ACCESS_KEY_ID`, `IMAGES_SECRET_ACCESS_KEY` | unset | R2's S3 endpoint and a token that reads and writes this one bucket |
| `IMAGES_RATE_PER_SECOND` | 10 | ceiling on downloads from TMDB |
| `IMAGES_RENEW_AFTER_DAYS` | 120 | |
| `IMAGES_MAX_RENEWALS_PER_RUN` | 20000 | the first fill comes due on one day; this spreads it over about 8, before the 135-day check |
| `IMAGES_RUN_BUDGET_MINUTES` | 60 | a run stops cleanly here, and the next one carries on |
| `IMAGES_MIN_COVERAGE` | 0 | the run fails below it; 0 only logs. Set to 0.99 after the first fill |
| `IMAGES_MAX_AGE_DAYS` | 135 | the run fails if a file the catalog names is older |

The `images` mode refuses to start without the three credentials. No other mode or the API reads
them.

The budget exists because a live run holds the worker's deploys. The first fill is run by hand with
a larger one.

### 6.3 A run

1. Read every distinct image path from the four tables and expand each to its sizes. Skip and count
   a path that is not `.jpg` or `.png`.
2. List the bucket.
3. **Store** what is missing, then **renew** what is older than the renewal age, oldest first, up
   to the cap. Each downloads from `https://image.tmdb.org/t/p` directly (`tmdb-proxy` forwards only
   `/3/*`) and writes the same key and content type as §5.2. The address is its own constant, never
   `TMDB_IMAGE_BASE`, which after the switch points at us.
4. A `404` is counted and skipped. A `429` honours `Retry-After` for the whole run. Any other
   failure is retried, then counted.
5. Judge the outcome and write the run's detail: wanted, stored, renewed, not found, failed,
   skipped, coverage, oldest age, and whether the budget ran out.

The storage client is `obstore` (typed, async, with an in-memory store for tests), behind a small
interface of our own: list, put.

### 6.4 When a run fails

- **Image coverage** at the end is under `IMAGES_MIN_COVERAGE`. Coverage is the share of wanted
  files that are stored. A file TMDB refuses counts against it; the 1% allows for those.
- Any file the catalog still names is older than `IMAGES_MAX_AGE_DAYS`.
- It crashes, or cannot list the bucket.

Single failures do not fail it.

## 7. The switch

One PR:

- `frontend/src/env.ts`: the fallback is `https://images.backlotter.com` in a production build and
  TMDB in development and tests.
- Both compose files: the `TMDB_IMAGE_BASE` default becomes `https://images.backlotter.com`.
  `config.py` keeps TMDB, for local development.
- The comments that call the two "the same value" as TMDB's, and `AGENTS.md`.

The setting names stay. Two values outside the repo can override the defaults, so check both before
the merge: the Workers Builds variable `VITE_TMDB_IMAGE_BASE` (delete it), and `TMDB_IMAGE_BASE` on
the two Coolify resources, where Coolify keeps the value it first read.

## 8. Verification

| Check | How | When |
| --- | --- | --- |
| The image host | `curl` a poster twice: `FETCHED`, then `STORED` | after its deploy |
| Refusals | a wrong size, a wrong extension and a page path on the hostname all `404` | after its deploy |
| No page uses TMDB | load home, feed, calendar, a film, a person, a studio and a franchise, and list the image hosts requested | after the switch |
| Mail | the admin digest preview's image URLs | after the switch |
| The job | one run by hand with a budget of 2 minutes | after its deploy |
| The first fill | runs by hand until coverage is 99%, about 4 hours | validation ticket |
| Every day after | the job asserts it itself (§6.4) | built in |

Renewal is not waited for. It is proved in tests with an old modified time, and by one hand run with
`IMAGES_RENEW_AFTER_DAYS=0` and a cap of 10, which must report 10 renewed.

**Monitors:** an Uptime Kuma push monitor for the job, and an HTTP check on one franchise poster.

## 9. Cost

Inside R2's free allowance: 10 GB, 1 million writes and 10 million reads a month, no bandwidth
charge. Workers Paid includes 10 million requests a month, then $0.30 a million.

## 10. Risks

- **A broken frontend deploy breaks images** in sent mail too. Accepted (IM-5).
- **Anyone can make us store any TMDB image** at an allowed size by asking for it. Each expires, and
  storage is $0.015 a GB-month, so nothing is built against it.
- **A preview build shares the production bucket.** It stores the same files under the same keys.
