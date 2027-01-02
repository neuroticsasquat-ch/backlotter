from functools import lru_cache
from typing import Literal, get_args

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# The host a stage's model is served by — the gateway's second axis, alongside the per-stage
# model settings that were already here (design §8). A `Literal` rather than a bare `str` so a
# misspelled provider fails the container at boot rather than the stage at its first call: the
# same discipline `rates_for` applies to an unknown `(provider, model)`.
#
# The names are duplicated from `llm.registry.PROVIDERS` rather than imported. `llm.gateway`
# reads `Settings`, so importing the `llm` package here would be a cycle — the same bind the
# retrieval constants below are in, and a test pins the two together the same way.
Provider = Literal["anthropic", "deepinfra", "deepseek"]

# A stage's effort (NEU-3011, D-3011.3): how hard its model is asked to think, on a provider
# that has the setting. Duplicated from `llm.types.Effort` rather than imported, for the
# `Provider` reason above; a test pins the two together.
Effort = Literal["low", "medium", "high", "xhigh", "max"]

# Which provider sends transactional mail (D-30). A `Literal` for the same reason `Provider`
# is one — a misspelled provider fails the container at boot rather than the signup that
# needed the mail — and duplicated from `mail.registry.MAIL_PROVIDERS` rather than imported,
# because `mail.gateway` reads `Settings` and importing the `mail` package here would be a
# cycle. A test pins the two together, exactly as it does for `Provider`.
MailProvider = Literal["resend", "noop"]

# `SLATE_WEEKDAY`'s values, in `date.weekday()` order — `WEEKDAYS.index(name)` is the number a
# date's `weekday()` returns on that day. Lower case because the value is typed into Coolify.
Weekday = Literal["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
WEEKDAYS: tuple[Weekday, ...] = get_args(Weekday)

# A rule-verdict side's mode (rule-verdicts spec §4.9). `off` never calls the rule; `shadow`
# stores its verdict beside the model's and changes no outcome; `on` lets the side decide.
RuleMode = Literal["off", "shadow", "on"]
# How the link and cluster stages split their jobs (NEU-3047, ADR-0035). `today` asks the link
# call identity and news value at once. `identity>cluster-news` runs the trained pre-model
# steps first (the inference service), asks the link call identity alone, and leaves news value
# to the cluster call.
LinkArrangement = Literal["today", "identity>cluster-news"]

# `API_BASE_URL`'s default: the dev API. Named because `mail.gateway` compares against it — a
# transmitting provider still on the default would mail a localhost unsubscribe link (DC-10).
DEFAULT_API_BASE_URL = "http://localhost:8000"


def secret_value(secret: SecretStr | None) -> str | None:
    """A secret setting's value, or None when it is unset **or empty**.

    Empty counts as unset because compose passes an unconfigured secret as `""`
    (`"${RESEND_API_KEY:-}"`), not as an absent variable. Call it where the value is used: a
    clear-text value held in a caller's local, under a name the SDK's denylist does not
    match, is back in the frame locals Sentry sends (NEU-3008)."""
    if secret is None:
        return None
    return secret.get_secret_value() or None


class Settings(BaseSettings):
    """Every credential is a `SecretStr` (NEU-3008): the database URLs, every `*_api_key`,
    `*_secret` and `*_token`, and every `healthcheck_*_url`, whose path is a Kuma push token.

    The Sentry SDK sends each frame's locals, and its scrubber matches variable *names*, so a
    `Settings` held as `settings`, `self` or `s` went to Bugsink with every secret in its repr.
    A `SecretStr` reprs as `'**********'` wherever it lands, in an event or a log line. Read one
    with `.get_secret_value()`, or `secret_value()` for an optional one.
    `tests/unit/test_config.py` fails a secret field declared as a plain `str`, for every
    name its `_SECRET_FIELD` pattern matches.
    """

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: SecretStr = Field(..., alias="DATABASE_URL")
    test_database_url: SecretStr | None = Field(default=None, alias="TEST_DATABASE_URL")
    # The engine's pool, per process (NEU-2271, D-2271.3, ADR-0028). Caps, not reservations:
    # overflow connections open on demand and close on return. Sized against the dedicated
    # Postgres's `max_connections` of 100: 30 for the API plus two `pipeline_run` tasks at
    # their cap is 90. The timeout is how long a request waits for a connection before the
    # app answers 503 (`overload.pool_exhausted_handler`) — ~20× a person read, not SQLAlchemy's
    # 30 s, so a request that can't get a connection fails fast instead of queueing.
    db_pool_size: int = Field(default=10, ge=1, alias="DB_POOL_SIZE")
    db_max_overflow: int = Field(default=20, ge=0, alias="DB_MAX_OVERFLOW")
    db_pool_timeout: float = Field(default=3.0, gt=0, alias="DB_POOL_TIMEOUT")
    # Requests the process admits at once before it sheds the rest with an immediate 503
    # (`overload.InFlightCap`, NEU-2285). The pool's 30 connections (NEU-2291, measured by
    # NEU-2286): the one process saturates at about 10 in flight, so every slot past that adds
    # waiting and no throughput. At the pool's size an admitted request never waits for a
    # connection, so every overload answer is an immediate shed, never the pool's 503 after
    # `DB_POOL_TIMEOUT`. Prod runs this default; resize it with the pool, not past it.
    max_in_flight_requests: int = Field(default=30, ge=1, alias="MAX_IN_FLIGHT_REQUESTS")
    admin_token: SecretStr = Field(..., alias="ADMIN_TOKEN")

    # Where TMDB API calls go: tmdb-proxy, `http://tmdb-proxy:8000/3` on the `coolify` network
    # in production. Required, with no default, because the proxy is the only route to TMDB that
    # works: it holds the one TMDB credential and the one TMDB budget shared with tvbf, and this
    # app holds neither (ops ADR-0012, NEU-2701). TMDB itself would answer every request 401.
    tmdb_base_url: str = Field(..., min_length=1, alias="TMDB_BASE_URL")
    tmdb_retry_max_attempts: int = Field(default=5, alias="TMDB_RETRY_MAX_ATTEMPTS")

    # Rolling release-date window + filters for the TMDB discover ingestion.
    tmdb_release_window_past_days: int = Field(default=0, alias="TMDB_RELEASE_WINDOW_PAST_DAYS")
    tmdb_release_window_future_days: int = Field(
        default=1095, alias="TMDB_RELEASE_WINDOW_FUTURE_DAYS"
    )
    tmdb_min_popularity: float = Field(default=1.0, alias="TMDB_MIN_POPULARITY")
    tmdb_min_runtime: int = Field(default=60, alias="TMDB_MIN_RUNTIME")
    tmdb_excluded_statuses_raw: str = Field(
        default="Released,Canceled", alias="TMDB_EXCLUDED_STATUSES"
    )

    # How long an undated film may stay quiescent — no `catalog.film_field_change` row and
    # no linked story — before `active_film_clause` drops it from the working set (ADR-0015).
    #
    # **Measured 2026-12-03 (NEU-1118); 365 is held and is no longer a placeholder.** A
    # dormant film is outside the retrieval index, so a story about it cannot link: the only
    # way back is a TMDB change found by the reduced-cadence refresh below. Replaying four
    # weeks of stories, a 60-day window cuts cap saturation from 55.7% to 4.2% and the seed
    # set by half, and loses 60 of 514 links (11.7%), most of them the first story ever
    # linked to a film admitted in August and cast or greenlit two months later. The share of
    # quiet films that get a story stops falling by 45 days (about 0.8% a month from there
    # on), so nothing inside the 94 days the data covers marks a safe N. Erring long costs
    # index size, cap saturation and seed-person requests; erring short stops linking stories
    # to films that are still being made, which is now a measured cost and not a guess. What
    # saturation costs in links was not measured. The first films cross 365 on 2027-08-11,
    # so this needs deciding again before then. Tables in
    # `docs/measurements/2026-12-03-neu-1118-dormancy-window.md`.
    sweep_dormancy_days: int = Field(default=365, ge=1, alias="SWEEP_DORMANCY_DAYS")
    # How often the sweep's refresh phase still re-fetches a dormant film. Dormancy is not
    # an exemption from refreshing — detecting the change that revives a film requires
    # reading it, so a dormancy that stopped the refresh would be a one-way door (§4.5) —
    # it is a *reduced cadence*. Held at 30 by the same measurement (NEU-1118): at N = 365
    # nothing is dormant, and of the links a 60-day window would put at risk, seven in ten had
    # no TMDB change before them for any cadence to find. If N is ever shortened, measure
    # this again with it; 7 is where the 60-day replay points. Erring short only costs
    # requests, erring long delays every revival by that much. It also paces the re-check of
    # films tombstoned as missing (NEU-1124).
    sweep_dormant_refresh_days: int = Field(default=30, ge=1, alias="SWEEP_DORMANT_REFRESH_DAYS")
    # How far back each of the sweep's carding phases reads its change history for events to
    # card (ADR-0014): status, credits, release dates, studios and franchises. A fixed rolling
    # window, not a watermark: re-reading a carded change is a no-op, so the overlap costs a
    # couple of indexed queries and means a failed sweep loses nothing. It is three things at
    # once. The day-one guard: a carder that ships onto history older than itself reads this
    # much of it and no more (2026-08-11 carded 21 status events where no floor would have
    # carded 51). The queue for the forward-dwell gate and the quarantine below, neither of
    # which has a table of its own. And the number of passes a change gets: a held change is
    # eligible from the fourth daily pass and in the window until the seventh, so carding can
    # fail three days running before one is lost.
    #
    # Held at 7 on a measurement (NEU-1123,
    # `docs/measurements/2026-12-03-neu-1123-event-lookback-window.md`). 5 is the lowest the
    # boot accepts at a 72h quarantine; it would have kept 3 events off that first pass, lost
    # 10 settled ones in the seven weeks measured, and left a held change two passes. Nothing
    # in the record asks for more than 7. A tranche flip is not a reason to revisit it:
    # admitting a film cards nothing (spec §5.3). Raising the quarantine is: at 7 days, 96h
    # leaves a held change three passes and 120h two.
    sweep_event_lookback_days: int = Field(default=7, ge=1, alias="SWEEP_EVENT_LOOKBACK_DAYS")
    # How long a credit detachment must age before it is eligible to card, so a rapid TMDB
    # re-attachment (a flap) is observed and suppressed rather than carded as a real departure
    # (NEU-1205). Forward-dwell: a removal cards only if the person does NOT re-attach within N
    # days after it. 0 disables the gate (reverts to plain NEU-1200). Must be <
    # SWEEP_EVENT_LOOKBACK_DAYS so a held removal is still in the rolling window when it becomes
    # eligible — understated by the same rounding as the quarantine below, because a dwell is
    # only ever observed at a sweep pass and its effective hold runs up to
    # `SWEEP_HOLD_ROUNDING_HOURS` (48h) past N days. Deliberately left unguarded even so: the
    # backfill backstops a mis-tuned N above the lookback (NEU-1401, D-1401.6). At the default 3
    # days that still leaves 48h of headroom against a 7-day window. Re-verify against prod.
    sweep_credit_dwell_days: int = Field(default=3, ge=0, alias="SWEEP_CREDIT_DWELL_DAYS")
    # How long a credit *attachment* must age before it is eligible to card (ADR-0017, D-3).
    # The generalisation of the dwell gate above to the other direction: an added credit cards
    # only once it has survived the window *and* is still attached, so an edit that was never
    # true — vandalism, a misfile — publishes nothing at all rather than publishing and being
    # corrected. 0 disables the hold (reverts to immediate carding). Hours rather than days
    # because the difference between 48 and 72 is a tuning step this must be able to express —
    # *not* because the curve turns over inside a day. It does not, and NEU-1372 found that
    # cannot even be observed at a daily ingest cadence: the log is stamped almost entirely in
    # one hour a day, nothing reverts before 18h, the mass sits at 24–36h, and there is a
    # genuine heavy tail past 96h.
    #
    # Must leave room for the sweep pass that *observes* the hold, not merely fit inside
    # SWEEP_EVENT_LOOKBACK_DAYS: eligibility is only ever checked at a pass, so the effective
    # hold runs up to `SWEEP_HOLD_ROUNDING_HOURS` (48h) longer than the value set here, and the
    # ceiling is the lookback in hours *minus 48* — 120h at a 7-day window, not 167h. Unlike the
    # dwell gate, which the removal backfill backstops, nothing recovers an attachment that ages
    # out unheld, which is why this constraint is *enforced* at boot
    # (`ingest.sweep.validate_sweep_configuration`) rather than only documented (NEU-1401).
    # Also the hold on production starts (NEU-3077): a move to `In Production` publishes only
    # once it has aged this long and is still the film's latest status change. One setting for
    # everything that waits, so the boot check below covers both.
    #
    # Default 72h. The M5 spike (D-4, NEU-1372) has since read the knee off `film_credit_change`;
    # whether to retune from its findings is a separate decision and a separate deploy.
    # Re-verify against prod.
    sweep_credit_quarantine_hours: int = Field(
        default=72, ge=0, alias="SWEEP_CREDIT_QUARANTINE_HOURS"
    )

    # How long the enumerate phase reuses a credits snapshot of a person who is on their walk
    # day (spec §4.4, NEU-2651). What makes a sweep that died partway resumable: a rerun inside
    # the window reuses everyone the dead run reached and fetches only the rest. Must stay under
    # a day, which `validate_sweep_configuration` enforces: at 24 the next day's sweep would
    # reuse this one's answers for the people whose walk day it is, and the staggered weekly
    # walk would skip them (ADR-0013 as amended 2026-12-01). `0` turns resume off; snapshots
    # are still written, and the weekly walk still reads them. No `ge=0` here, so that the boot
    # check owns both bounds and names the setting in one message.
    sweep_enumerate_reuse_hours: int = Field(default=12, alias="SWEEP_ENUMERATE_REUSE_HOURS")
    # How often the enumerate phase asks TMDB again for one person's credits, in days
    # (ADR-0013 as amended 2026-12-01, NEU-2704). Each person has a walk day in the cycle, so a
    # seventh of the enumerated set comes due each day; a person with no snapshot, a new seed
    # or a new follow, is walked the day they appear. Not a longer reuse window: that one is a
    # resume mechanism with its own bound. `1` is the daily walk of every person.
    sweep_enumerate_rewalk_days: int = Field(default=7, ge=1, alias="SWEEP_ENUMERATE_REWALK_DAYS")
    # Whether the enumerate phase diffs TMDB's daily movie export for new films and for
    # catalog films that left it (NEU-2704). Off, the sweep finds a new film only when the
    # weekly walk reaches one of its people, up to `SWEEP_ENUMERATE_REWALK_DAYS` later. The
    # kill switch for the one dependency the sweep has outside the TMDB API.
    sweep_export_diff_enabled: bool = Field(default=True, alias="SWEEP_EXPORT_DIFF_ENABLED")

    # How far back the Tier-A short-circuit will look to pair a trade story with a credit
    # attachment (ADR-0017, D-5; NEU-1371). Read from both ends: the cluster stage publishes a
    # film's pending attachments no older than this when a story card names the person, and the
    # sweep loader retires a pending attachment that finds a story card no older than this
    # before it. `0` disables the short-circuit in both directions, which restores the
    # pre-NEU-1371 duplicate.
    #
    # It must comfortably exceed SWEEP_CREDIT_QUARANTINE_HOURS, because the whole point is to
    # catch a story that lands while the attachment is still held: a window shorter than the
    # hold would let a change clear quarantine and card beside the story that already reported
    # it. 14 days is the 72h default plus generous slack, which is what buys the tolerance —
    # the trades commonly run a casting story days before or after TMDB records the credit.
    #
    # Not enforced at boot, unlike the quarantine/lookback pair: mis-tuning this publishes a
    # duplicate card, which is visible on the feed and fixable forward, where a hold outliving
    # its window silently publishes nothing at all and is not.
    sweep_story_confirm_days: int = Field(default=14, ge=0, alias="SWEEP_STORY_CONFIRM_DAYS")

    # The three sanity holds (ADR-0017, D-8, NEU-1370). Where quarantine asks whether an edit
    # survived, these ask whether it is possible at all, and they hold on the *person* rather
    # than on the clock. All three are `ge=1`: unlike the two gates above, none has a coherent
    # "0" — a burst threshold of zero would hold every attachment ever made, and a zero-year
    # posthumous or age bar would hold every credit of everyone TMDB holds a date for. Turning
    # one off is a code change, not a Coolify edit, which is the right cost for removing a
    # defacement check.
    #
    # How many films one person may be attached to on one observation day before every one of
    # those attachments is held as a burst. 20 is a placeholder set from the shape of the
    # attack rather than from measurement: a real person reaching twenty *new* seed-grade
    # credits inside a day is vanishingly rare, and one attachment run of a vandalised person
    # id routinely passes it. Retune against `film_credit_change` once M5 has holds in prod.
    sweep_sanity_max_films_per_day: int = Field(
        default=20, ge=1, alias="SWEEP_SANITY_MAX_FILMS_PER_DAY"
    )
    # How long after a recorded death a credit is still ordinary. Completed films, archive
    # footage and posthumous voice work all land inside a couple of years, so the check is for
    # credits arriving long after — 2 years, which is comfortably past the release lag of a
    # film that was already shooting.
    sweep_sanity_posthumous_years: int = Field(
        default=2, ge=1, alias="SWEEP_SANITY_POSTHUMOUS_YEARS"
    )
    # The studio half's one sanity check (EF-5, NEU-1433): how many films a single production
    # company may be recorded as attaching to on one observation day. Reaching the threshold is
    # enough — a company with N or more same-day attachments has every one of them withheld, the
    # `>=` `SWEEP_SANITY_MAX_FILMS_PER_DAY` already uses. D-8's shape with its own number, and
    # the number has to be a very different one — a person reaching twenty new seed-grade
    # credits in a day is vanishingly rare, while a studio genuinely picking up a slate in one
    # TMDB editing session is not.
    #
    # 100 is a placeholder set from the shape of the attack rather than from measurement, and
    # set deliberately generously because this check has no escape hatch: the credit holds keep
    # an `ingest.credit_hold` row an admin can release by hand (`ingest.credit_holds`), while
    # this one is stateless and a withheld run that never falls below the threshold simply ages
    # out of the rolling window uncarded. Retune against `film_company_change` once there is a
    # distribution to read. `0` turns the check off, which is safe here precisely because there
    # are no hold rows to strand.
    sweep_company_sanity_max_films_per_day: int = Field(
        default=100, ge=0, alias="SWEEP_COMPANY_SANITY_MAX_FILMS_PER_DAY"
    )
    # The age below which a seed-grade credit is implausible on its face. 3 rather than 5:
    # infants really are cast, and a bar set where a genuine credit lives would hold real
    # casting announcements to catch a vandal who could equally have typed 1 as 4.
    sweep_sanity_min_age_years: int = Field(default=3, ge=1, alias="SWEEP_SANITY_MIN_AGE_YEARS")

    # The theatrical half of the watch-provider poll's scoped set (D-27): a film is polled
    # while its US theatrical governing date is between these two ages, in days. The floor
    # keeps the poll off films still in their theatrical window, where a home release is not
    # yet plausible and a daily request would buy nothing; the ceiling is where a film that
    # never got one stops costing a request a day forever. A film somebody follows by title is
    # polled regardless of both — somebody is waiting on that answer (EF-14).
    #
    # `max_age_days` is also the **alert window** (`catalog.queries.alert_window_clause`,
    # D-1414.2, D-46), and the two no longer describe one quantity. EF-14 severed that: a
    # follow covers nothing by date any more, so what the window bounds now is which films an
    # entity page lists as recently released and which an import may propose (EF-21). Tuning
    # this still moves both, so it is still one number to reason about — but the second half of
    # it is a catalog cut, not a delivery rule.
    #
    # The ceiling is 365 and is **no longer a placeholder** (D-1417.2, NEU-1417). The streaming
    # debut is the availability beat most readers wait for, so the window has to reach it rather
    # than the digital one: studio pay-1 windows run from about 45 days to about 240 days past
    # theatrical, and a foreign title reaches US streaming later still. A year covers them with
    # margin, and it costs the poll nothing measurable — admission skips `Released` films
    # (`ingest.tmdb.filters.classify_skip`), so the catalog holds no back catalogue for the ceiling
    # to let in, and the rule-1 set measured the same size at 365 as at 200 (97 vs 98 films,
    # 2026-09-20). The floor stays 14 and stays a placeholder in the §4.5 sense — nothing has
    # measured it, and erring narrow there costs requests during the theatrical window where a home
    # release is not yet plausible.
    provider_poll_min_age_days: int = Field(default=14, ge=0, alias="PROVIDER_POLL_MIN_AGE_DAYS")
    provider_poll_max_age_days: int = Field(default=365, ge=1, alias="PROVIDER_POLL_MAX_AGE_DAYS")

    # The sweep's master switch: off means it still
    # enumerates and still reports, but writes nothing (spec §7.3). Kept separate from the
    # three tranche flags below so a rollback is one move and does not disturb the ramp.
    sweep_enabled: bool = Field(default=False, alias="SWEEP_ENABLED")
    # Admission ramps one seed grade at a time — directors, then writers, then top-5 cast
    # (§7.4) — so the retrieval-health guard reacts to a 1,446-person expansion before a
    # 7,519-person one, and a precision drop names the grade that caused it. Every flag
    # ships false whatever the ramp has reached: which tranches are *open* is env, so
    # opening one is a Coolify change rather than a deploy, and closing it is the same move
    # in reverse. Directors went live 2026-08-11 (NEU-1086); **writers went live
    # 2026-08-12**, and the first sweep with it open admitted 407 films, 138 of them reached
    # through a writer credit with no director attached — against the +270 the pre-flip probe
    # predicted as a lower bound. Cast is still closed.
    #
    # **Writers is a supported path as of NEU-1089**, and a deliberately small step. Measured
    # on the pre-expansion probe, counting only films no director reached (spec §7.4, §4.3):
    # **+270 films**, about 12% catalog growth on top of the directors tranche's 639, at a
    # status profile close to directors' — `Rumored` is 18% against 19%, and the rest sits
    # within four points. Read it as a lower bound: the probe predates the directors flip,
    # whose admissions have since contributed 486 seed people that reach films it could not
    # see. What it buys is the earliest signal the product can get — a script with no
    # director attached to it yet.
    #
    # It costs **no additional enumerate requests**, which corrects the ticket: the seed query
    # is not tranche-scoped, so every seed person at all three grades — 7,666 of them after
    # the directors flip (§4.3) — is already enumerated on every sweep, and the writers
    # grade's 1,745 are among them. Enumerating regardless of the flags is deliberate: it is
    # what makes `withheld` and the attachment histogram an honest answer to "what would
    # opening this tranche admit". Flipping the flag adds the refresh cost of 270 more films
    # and whatever seeds they contribute back (§3.3), not a fresh grade's worth of requests.
    #
    # **No tuning constant moves with it.** The corroboration threshold was measured against
    # the *director-reached* distribution (below), and +270 films at a near-identical status
    # profile is not evidence to reopen it; T and K were re-derived at NEU-1088 over a
    # catalog this grows by ~12%, and `link/retrieval/select.py` already prices that as
    # likely moving nothing. The cast tranche is where both are expected to move.
    #
    # **Cast is a supported path as of NEU-1090**, and it is the one that stresses the system:
    # **+2,341 films**, which against a post-writers catalog of roughly 2,500 is about a 93%
    # increase — near enough to say it doubles the catalog, and note the ticket's "104%" takes
    # the *pre*-writers baseline. The same correction as above applies to its seed-count claim
    # too: cast does not add 5,299 seed people or take the set "to its full 7,519", because
    # the query is not tranche-scoped and they are all enumerated today. What doubles is the
    # refresh phase, and the rate at which admitted films contribute their own cast back.
    #
    # It is also, against the premise the ramp was designed on, the **cleanest** grade by
    # status: 7% `Rumored` against directors' 19%, and 62% already `In Production` or `Post
    # Production`. Top-billed cast attach late, so by the time casting is announced the film
    # is usually real. The §7.4 ramp order still stands, but on **retrieval-precision**
    # grounds — collision risk scales with catalog size however real the films are — not on
    # the vaporware grounds originally argued. Do not plan it expecting to raise the
    # corroboration threshold; the data points the other way. Nor to tighten the billing cut
    # (see `catalog/seed_grade.py`, where that was measured and rejected).
    #
    # **Expect it to breach the retrieval soft tier, by design** — breaching is what schedules
    # the third T/K pass rather than leaving it to be rediscovered by hand. How far past the
    # threshold is deliberately not projected here; `link/retrieval/health.py` owns that
    # reasoning, including why the obvious linear extrapolation is a floor rather than an
    # estimate. The *hard* tier is the one to actually fear, and zero-candidate falls as the
    # catalog grows.
    #
    # **Flip each one only once retrieval health is green on the tranche before it** —
    # directors before writers, writers before cast. That sequencing is the only thing that
    # ever says which seed grade cost precision; two grades degrading at once are
    # indistinguishable, which is the whole reason the ramp is three moves and not one.
    #
    # **Flip in the window after a reading, not the evening before.** The daily order is the
    # sweep at 07:00 UTC and the link run that measures at 09:05, so a flag set overnight
    # admits its grade two hours *before* the next reading is taken — and that reading then
    # covers both grades at once, which is the one thing the ramp exists to prevent. The
    # grade below it never gets a clean measurement, and no later run can recover one.
    sweep_admit_directors: bool = Field(default=False, alias="SWEEP_ADMIT_DIRECTORS")
    sweep_admit_writers: bool = Field(default=False, alias="SWEEP_ADMIT_WRITERS")
    sweep_admit_cast: bool = Field(default=False, alias="SWEEP_ADMIT_CAST")
    # The fourth tranche (D-50), and the only one that is not a seed grade: it admits a
    # candidate reached *only* through a non-seed credit of somebody a user follows (EF-2).
    # Off by default like the three above, and for the same reason — opening it is an env
    # change rather than a deploy — but it does not belong in their ramp order, because it
    # is not a wider cut of the same evidence. A follow is one user saying this person is worth
    # a request; the ramp exists to attribute a precision drop to a seed grade, and this flag's
    # reading is about the follow graph instead. The credit *history* half of the same decision
    # (D-49) needs no flag: it records for whoever is followed, and records nothing extra while
    # nobody follows anyone that widely.
    sweep_admit_followed: bool = Field(default=False, alias="SWEEP_ADMIT_FOLLOWED")
    # How many distinct seed people must reach an undated film before it may be admitted
    # (§4.1). One director attachment is the earliest and most valuable signal the product
    # sells; it is also exactly what a speculative TMDB entry looks like, and §4.2 left that
    # tension open for measurement rather than taste.
    #
    # **Measured 2026-08-11 (NEU-1087); 1 is no longer a placeholder.** The probe ran against
    # a snapshot taken minutes before the directors tranche opened — the pre-expansion
    # distribution, which cannot be retaken — and found 639 director-reached candidates of
    # 3,250. Raising the bar to 2 cuts that by 60% while the `Rumored` share, the only
    # available signature of a speculative entry, does not move: 19.4% -> 19.6%. Of the 384
    # films it would drop, 19.3% are `Rumored`, indistinguishable from the base rate — so 2
    # does not select against vaporware, it selects against being early, which is the signal
    # the product sells. It would also discard 113 films already `In Production` or `Post
    # Production` to remove 74 `Rumored` ones. Only at 3 does the `Rumored` share fall, on a
    # tranche of 87. Full table in spec §4.3.
    #
    # **The cast tranche does not reopen this either (NEU-1090).** The ramp was scoped
    # expecting cast to be the grade that forced the bar up, being the loosest signal; by
    # status it is the tightest of the three, so the tranche that was going to demand a
    # higher threshold is instead the argument for leaving it alone.
    #
    # Ground truth is still owed: "was it real" properly means what fraction later went
    # dormant, and nothing can go dormant until 2027 at the current N (NEU-1118). Status is
    # a proxy. If that figure ever contradicts this, it wins.
    sweep_corroboration_threshold: int = Field(
        default=1, ge=1, alias="SWEEP_CORROBORATION_THRESHOLD"
    )

    anthropic_api_key: SecretStr = Field(..., alias="ANTHROPIC_API_KEY")
    # Optional, deliberately unlike ANTHROPIC_API_KEY above: every deploy today is Anthropic
    # for all four stages, and requiring these would break every one of them for a capability
    # none of them uses (design §8). Boot-time validation (NEU-981) is what makes optional
    # safe — it asserts a credential exists for each *configured* provider, at startup.
    deepinfra_api_key: SecretStr | None = Field(default=None, alias="DEEPINFRA_API_KEY")
    deepseek_api_key: SecretStr | None = Field(default=None, alias="DEEPSEEK_API_KEY")
    link_model: str = Field(default="claude-haiku-4-5", alias="LINK_MODEL")
    link_provider: Provider = Field(default="anthropic", alias="LINK_PROVIDER")
    cluster_model: str = Field(default="claude-sonnet-4-6", alias="CLUSTER_MODEL")
    cluster_provider: Provider = Field(default="anthropic", alias="CLUSTER_PROVIDER")
    link_confidence_floor: float = Field(default=0.7, alias="LINK_CONFIDENCE_FLOOR")
    link_recency_days: int = Field(default=4, alias="LINK_RECENCY_DAYS")
    # Re-derived at NEU-1001. The old 15 was chosen when a ~46k-token roster prefix was
    # cached and amortized across the batch; the retrieval path sends no prefix, so what
    # bounds the batch now is the **reply**: `_MAX_TOKENS` caps it at 2048, and a batch
    # whose reply is truncated fails to parse and takes every story in it down. At 20 the
    # worst-case reply measures 1,183 tok (58% of the ceiling) while the instruction block
    # falls to 11.4% of the request, against 14.7% at 15. A batch of 40 overruns the reply
    # ceiling outright.
    link_batch_size: int = Field(default=20, alias="LINK_BATCH_SIZE")
    # 8192, not 4096, since NEU-1360: the cluster reply now carries the per-story mention
    # tuples (a verbatim `evidence_span` each) in the same JSON object as the groups. A reply
    # cut off at the ceiling is not a partial loss — `parse_cluster_groups` returns None and
    # the whole film's clustering raises — so the headroom is what keeps a busy film from
    # failing on a beat it used to cluster fine.
    link_cluster_max_tokens: int = Field(default=8192, alias="LINK_CLUSTER_MAX_TOKENS")
    link_cluster_attach_limit: int = Field(default=25, alias="LINK_CLUSTER_ATTACH_LIMIT")
    link_singular_dedup_days: int = Field(default=14, alias="LINK_SINGULAR_DEDUP_DAYS")
    link_release_change_window_days: int = Field(
        default=14, alias="LINK_RELEASE_CHANGE_WINDOW_DAYS"
    )
    # T and K for `link.retrieval.select`. T was re-derived at NEU-2742 over the post-cast-
    # tranche catalog (9,765 active films); K went back from 119 to 47 at NEU-2779, once
    # placeholder titles ranked first among tied scores — see that module's docstring, and the
    # candidate-retrieval design spec §5.15–§5.16 for the tuning record. The
    # *project* spec §7.2 is a different document; it is what made each pass a ticket rather
    # than a follow-on. They stay settings so a catalog expansion can be answered by config
    # rather than by a deploy. They mirror the selector's own module defaults; `config` cannot
    # import those (retrieval/index.py reads settings, so it would be a cycle), so a test pins
    # the two together instead.
    #
    # **K is the lever; T is held for links, not for the guard.** T=0.6 no longer breaches the
    # hard ceiling (2.3% zero-candidate on today's catalog), but it drops every pick scoring the
    # 0.5 floor — the placeholder titles the undated-film expansion admits. Raising T from env
    # trades those links for prompt size; do it knowingly.
    link_retrieval_threshold: float = Field(
        default=0.5, ge=0.0, le=1.0, alias="LINK_RETRIEVAL_THRESHOLD"
    )
    link_retrieval_max_candidates: int = Field(
        default=47, ge=1, alias="LINK_RETRIEVAL_MAX_CANDIDATES"
    )
    # The hard-breach guard (NEU-1002, ADR-0010): a zero-candidate rate above the ceiling
    # finalizes the run `failed`, which aborts the daily chain and pings the deadman. Mirrors
    # `link.retrieval.health`'s own constants — same duplication, same pinning test, same
    # reason — and both stay settings so an incident is answered from env: 1.0 disarms the
    # guard, and the minimum denominator is what stops a quiet news day tripping it.
    #
    # Tightened 0.25 → 0.10 at NEU-1088. The ceiling has to stay *below* what a mis-set T
    # would produce or it cannot catch the failure ADR-0010 names, and the gap had gone
    # slack: zero-candidate falls as the catalog grows, so T=0.6's rate fell from 32.6% to
    # 25.6% and left 0.25 clearing it by 0.6pp (spec §5.13). **Left at 0.10 at NEU-1135**,
    # where T=0.6 measures 18.4% — still caught, but the margin is down to 8.4pp from 15.6pp.
    # The decay has not stopped; the next pass re-checks it rather than assuming it holds.
    # **Held at 0.10 at NEU-2742, though it no longer catches a mis-set T at all**: T=0.6 now
    # measures 2.3% and T=1.0 4.1%. See `link.retrieval.health` for why it was not lowered.
    link_retrieval_max_zero_candidate_rate: float = Field(
        default=0.10, ge=0.0, le=1.0, alias="LINK_RETRIEVAL_MAX_ZERO_CANDIDATE_RATE"
    )
    # The hard tier's second check (NEU-2780): a run whose mean offered set falls under this
    # floor finalizes `failed` too. It is what catches a mis-set T now — T=0.6 cuts the mean
    # from ~41 to under 7 while its zero-candidate rate stays near 2%. 20 is about half the
    # lowest healthy run on record (36.3); 0.0 disarms it. A capped mean cannot exceed K, so
    # lowering K below about 25 trips it: move the floor with K (see `link.retrieval.health`).
    link_retrieval_min_mean_candidates: float = Field(
        default=20.0, ge=0.0, alias="LINK_RETRIEVAL_MIN_MEAN_CANDIDATES"
    )
    link_retrieval_health_min_stories: int = Field(
        default=50, ge=0, alias="LINK_RETRIEVAL_HEALTH_MIN_STORIES"
    )
    # The soft tier (NEU-1088 §3.6): a cap-saturation rate above this flags the health row
    # and names itself in the run's detail line. It does **not** fail the run — saturation is
    # drift, and `run_daily` is fail-fast. **Re-derived at NEU-2742, 0.05 → 0.18**: the cast
    # tranche took saturation at K=47 to ~60%, a breach on every run, and at the new K=119 the
    # floor is 6.7%, so 0.18 restores the ~2.7x margin the tier was designed with.
    # **Re-derived at NEU-2779, 0.18 → 0.75**: K went back to 47 once the tie-break put
    # placeholders first, and saturation at K=47 is ~60% by design, so the tier is now a drift
    # alarm set above that reading (see `link.retrieval.health`).
    link_retrieval_saturation_warn_rate: float = Field(
        default=0.75, ge=0.0, le=1.0, alias="LINK_RETRIEVAL_SATURATION_WARN_RATE"
    )
    # The rule's reject side (bl: Rule Verdicts, ADR-0033). In `shadow` the link stage runs
    # `link.rule.decide` on every story with a candidate set and stores the verdict in
    # `news.story.link_rule`; the model still decides every story. In `on` a story the rule
    # rejects skips the model and is written as a rule rejection (NEU-2956). There is no
    # link-side setting: ADR-0033 closed the link side, so a rule link is never acted on, and
    # shadow stores one for information only.
    link_rule_reject_mode: RuleMode = Field(default="off", alias="LINK_RULE_REJECT_MODE")
    # The audit sample (NEU-2957, rule-verdicts spec §4.9). With the reject side `on`, each run
    # still sends this share of its rule rejections to the model; the rule verdict stands and
    # the model's answer goes to `link_rule.audit`. Audit agreement over the trailing 7 days of
    # health rows logs a warning under the soft floor and finalizes the run `failed` under the
    # hard one, but neither reads fewer than the minimum audited stories. A floor of 0 disarms
    # its tier. The defaults repeat `link.rule_health`'s, pinned by a test.
    link_rule_audit_rate: float = Field(default=0.05, ge=0.0, le=1.0, alias="LINK_RULE_AUDIT_RATE")
    link_rule_audit_soft: float = Field(default=0.97, ge=0.0, le=1.0, alias="LINK_RULE_AUDIT_SOFT")
    link_rule_audit_hard: float = Field(default=0.90, ge=0.0, le=1.0, alias="LINK_RULE_AUDIT_HARD")
    link_rule_audit_min: int = Field(default=50, ge=0, alias="LINK_RULE_AUDIT_MIN")
    # The link stage's arrangement (NEU-3047, ADR-0035). One setting moves the news-value
    # classifier, the ranker and the identity link prompt together, because the hold-out
    # judged them as one unit: there is no flag per step. It governs the link stage only; the
    # cluster stage reads each story's `link_basis`, so switching either way is safe at any
    # moment. `identity>cluster-news` needs `ML_SERVICE_URL`, the inference service
    # (`backlotter-ml`), and refuses `LINK_RULE_REJECT_MODE=on`
    # (`validate_arrangement_configuration`).
    link_arrangement: LinkArrangement = Field(default="today", alias="LINK_ARRANGEMENT")
    ml_service_url: str | None = Field(default=None, alias="ML_SERVICE_URL")
    # Classifier health (NEU-3047, D-3047.12): the share of a link run's scored stories the
    # classifier rejects. Outside [low, high] flags the health row and names itself in the
    # run's detail; at or over `max` the run finalizes `failed`. Neither tier reads a run of
    # fewer scored stories than the minimum. The hold-out's share was 0.518, 0.43 to 0.76 by
    # day. The defaults repeat `link.classifier_health`'s, pinned by a test.
    link_classifier_reject_warn_low: float = Field(
        default=0.30, ge=0.0, le=1.0, alias="LINK_CLASSIFIER_REJECT_WARN_LOW"
    )
    link_classifier_reject_warn_high: float = Field(
        default=0.80, ge=0.0, le=1.0, alias="LINK_CLASSIFIER_REJECT_WARN_HIGH"
    )
    link_classifier_reject_max: float = Field(
        default=0.95, ge=0.0, le=1.0, alias="LINK_CLASSIFIER_REJECT_MAX"
    )
    link_classifier_health_min_stories: int = Field(
        default=50, ge=0, alias="LINK_CLASSIFIER_HEALTH_MIN_STORIES"
    )
    # Person resolution (D-21, M4). Thresholds rather than constants because M4 ships before
    # there is a corpus of resolved mentions to tune them against, and the first weeks of
    # `/admin/resolution` are what will say whether the band is too wide or too narrow —
    # an answer that should reach production from env rather than from a deploy.
    #
    # They mirror `link.resolve.scoring`'s own module defaults, which carry the derivation;
    # `config` cannot import them (that module reads none of this, but the pair is pinned by
    # a test either way, the same arrangement the retrieval settings use).
    resolve_accept_floor: float = Field(default=0.5, ge=0.0, le=1.0, alias="RESOLVE_ACCEPT_FLOOR")
    resolve_accept_margin: float = Field(
        default=0.12, ge=0.0, le=1.0, alias="RESOLVE_ACCEPT_MARGIN"
    )
    # One `/search/person` request per uncached mention, so this is a request budget as much
    # as a work limit: the first run after deploy faces every mention clustering has ever
    # extracted. The remainder is the next run's backlog, not a loss.
    resolve_mentions_per_run: int = Field(default=500, ge=0, alias="RESOLVE_MENTIONS_PER_RUN")
    # The kill switch. Resolution is the one part of the link stage that talks to TMDB, so an
    # outage there is answered by turning it off for a day rather than by letting the pass
    # burn its budget on retries — the mentions keep until it is back on.
    resolve_enabled: bool = Field(default=True, alias="RESOLVE_ENABLED")
    # The `resolve` gateway stage (D-22): the closed-set tiebreak the scoring pass routes its
    # narrow band to. Sonnet rather than the Haiku the other three stages default to, on
    # volume *and* on difficulty: D-22 targets ≤10% of mentions, and the band is by
    # construction the case deterministic features could not separate — two people TMDB knows
    # by the same name. That is the wrong-Chris-Evans failure M4 exists to make impossible,
    # so it is the one stage where the cheaper model is the false economy.
    resolve_model: str = Field(default="claude-sonnet-4-6", alias="RESOLVE_MODEL")
    resolve_provider: Provider = Field(default="anthropic", alias="RESOLVE_PROVIDER")
    summary_model: str = Field(default="claude-haiku-4-5", alias="SUMMARY_MODEL")
    # Named for the setting beside it, not for the stage: the stage is `summarize`, and
    # `Gateway` owns that one-line mapping rather than renaming a live env var.
    summary_provider: Provider = Field(default="anthropic", alias="SUMMARY_PROVIDER")
    summary_prompt_version: str = Field(default="9", alias="SUMMARY_PROMPT_VERSION")
    # Each stage's effort (NEU-3011, D-3011.3), unset by default, which leaves the model at its
    # own default. Sent to Anthropic only: a stage on DeepInfra or DeepSeek ignores its effort,
    # so the env-only rollback of ADR-0012 works with these left set. An effort the stage's
    # Anthropic model does not accept fails the boot (`validate_stage_configuration`). Only
    # `low` and the default are measured (`scripts/probe_claude_models.py`); re-run the probe
    # before setting a higher one.
    link_effort: Effort | None = Field(default=None, alias="LINK_EFFORT")
    cluster_effort: Effort | None = Field(default=None, alias="CLUSTER_EFFORT")
    summary_effort: Effort | None = Field(default=None, alias="SUMMARY_EFFORT")
    resolve_effort: Effort | None = Field(default=None, alias="RESOLVE_EFFORT")

    @field_validator(
        "link_effort", "cluster_effort", "summary_effort", "resolve_effort", mode="before"
    )
    @classmethod
    def _empty_effort_is_unset(cls, value: object) -> object:
        """The compose files pass `"${LINK_EFFORT:-}"`, so an unset effort arrives as ""."""
        return None if value == "" else value

    feed_recency_days: int = Field(default=3, alias="FEED_RECENCY_DAYS")

    ingest_consecutive_failure_threshold: int = Field(
        default=10, alias="INGEST_CONSECUTIVE_FAILURE_THRESHOLD"
    )
    # How long a `running` run may go without a heartbeat before startup/scheduled-task
    # cleanup cancels it. Read against `last_progress_at`, not `started_at` (NEU-1117), so
    # this bounds *silence*, not total runtime: ~5x the longest legitimate gap anywhere
    # (one retrying LLM batch) and 30x the sweep's heartbeat interval. It was 15 when it
    # meant runtime, which cancelled live multi-hour sweeps on any restart.
    ingest_stale_run_minutes: int = Field(default=30, alias="INGEST_STALE_RUN_MINUTES")

    # Uptime Kuma push URLs, the deadman for each scheduled job (see
    # upmovies.pipeline_run). Optional: unset → the ping is a no-op, so local/dev runs of
    # `python -m upmovies.pipeline_run` don't need them. `daily` runs the full chain
    # (tmdb → feeds → link → synthesize); `hourly` runs the same feeds pass alone; `sweep`
    # runs the undated-film pass as its own job ahead of daily, with its own deadman
    # because a sweep that stops running is invisible in the daily chain's ping (§6.1).
    healthcheck_daily_url: SecretStr | None = Field(default=None, alias="HEALTHCHECK_DAILY_URL")
    healthcheck_hourly_url: SecretStr | None = Field(default=None, alias="HEALTHCHECK_HOURLY_URL")
    healthcheck_sweep_url: SecretStr | None = Field(default=None, alias="HEALTHCHECK_SWEEP_URL")
    # `providers` is the D-27 poll, its own job and so with its own deadman for the same
    # reason the sweep has one: it is not a stage in the daily chain, so a poll that stopped
    # running would leave every other check green while the home-release beat went silent.
    healthcheck_providers_url: SecretStr | None = Field(
        default=None, alias="HEALTHCHECK_PROVIDERS_URL"
    )
    # `notify` is the M7 decision pass (D-31), scheduled after the daily chain rather than
    # inside it: the chain publishes the events, and a decision pass that ran as a fifth stage
    # would abort with it and mail nobody about the four stages that did succeed. Its own
    # deadman for the same reason as the two above — and a sharper one, because this pass
    # failing is silence for the *user*, not just for the catalogue.
    healthcheck_notify_url: SecretStr | None = Field(default=None, alias="HEALTHCHECK_NOTIFY_URL")
    # `digest daily` and `digest weekly` are the M7 digest sender (D-33) on two slots — one per
    # cadence, because a push monitor has one interval and a daily check cannot also
    # expect a weekly ping. Each carries its own deadman for the notify slot's reason: the
    # failure this reports is silence for the user.
    healthcheck_digest_daily_url: SecretStr | None = Field(
        default=None, alias="HEALTHCHECK_DIGEST_DAILY_URL"
    )
    healthcheck_digest_weekly_url: SecretStr | None = Field(
        default=None, alias="HEALTHCHECK_DIGEST_WEEKLY_URL"
    )
    # `purge` removes accounts past their pending-deletion date and expired sessions (AM-22,
    # ADR-0030), as its own job with its own deadman, started by Prefect on the worker (NEU-2658):
    # if it stops, nothing is ever purged, and nothing else would notice — the terms' 30-day
    # promise would break silently.
    healthcheck_purge_url: SecretStr | None = Field(default=None, alias="HEALTHCHECK_PURGE_URL")
    # `images` fills the image host's bucket ahead of the visitors (NEU-3106, IM-1), on its own
    # slot with its own deadman: if it stops, only images nobody has viewed since are missing,
    # which nothing else would notice until TMDB had an outage.
    healthcheck_images_url: SecretStr | None = Field(default=None, alias="HEALTHCHECK_IMAGES_URL")
    # The product's one slate day (DC-2). The daily slot reads it — on this weekday a daily
    # reader gets the slate after their cards — and it documents the day the weekly
    # Coolify slot must be scheduled on, which the repo cannot enforce (AGENTS.md). The weekly
    # send always carries the slate, whatever day it runs; the two must agree or daily and
    # weekly readers get their slates on different days.
    slate_weekday: Weekday = Field(default="thursday", alias="SLATE_WEEKDAY")

    log_level: str = Field(default="INFO", alias="LOG_LEVEL")

    cors_allowed_origins_raw: str = Field(
        default="https://app.upmovies.localhost", alias="CORS_ALLOWED_ORIGINS"
    )
    public_base_url: str = Field(default="http://localhost:5173", alias="PUBLIC_BASE_URL")
    # The API's own public origin, no trailing slash (DC-10). `PUBLIC_BASE_URL` above is the
    # frontend's, and until the digest's `List-Unsubscribe` header nothing here needed this
    # one: the only API-origin link a user held (the `.ics` URL) is assembled by the frontend.
    # A mail header has no frontend to assemble it. Its own setting rather than a path under
    # the frontend origin, because the production proxy shape is not the backend's to know.
    # `validate_mail_configuration` refuses a transmitting provider on the default.
    api_base_url: str = Field(default=DEFAULT_API_BASE_URL, alias="API_BASE_URL")
    # Where poster paths are served from, without a size segment. Local development keeps TMDB's
    # image CDN here; production's compose files default it to our own image host,
    # `https://images.backlotter.com` (ADR-0036, NEU-3105), as the frontend's production build
    # does for `VITE_TMDB_IMAGE_BASE`. The backend needs its own because a *mail* carries
    # absolute image URLs — there is no page around the `<img>` to resolve a relative path
    # against, and no JS to build one at render time.
    tmdb_image_base: str = Field(default="https://image.tmdb.org/t/p", alias="TMDB_IMAGE_BASE")

    # The images job (NEU-3106, ADR-0036, spec §6.2). The bucket is the image host's, and the
    # token reads and writes that one bucket through R2's S3 endpoint. The `images` mode refuses
    # to start without the endpoint and both keys (`ingest.images.validate_images_configuration`);
    # no other mode and not the API reads them. Compose passes an unset one as "", which counts
    # as unset.
    images_bucket: str = Field(default="backlotter-images", alias="IMAGES_BUCKET")
    images_s3_endpoint: str | None = Field(default=None, alias="IMAGES_S3_ENDPOINT")
    images_access_key_id: SecretStr | None = Field(default=None, alias="IMAGES_ACCESS_KEY_ID")
    images_secret_access_key: SecretStr | None = Field(
        default=None, alias="IMAGES_SECRET_ACCESS_KEY"
    )
    # A ceiling on downloads from TMDB, whose limit is far above it: the job is not in a hurry.
    images_rate_per_second: int = Field(default=10, ge=1, alias="IMAGES_RATE_PER_SECOND")
    # A run stops cleanly here and the next carries on from the bucket listing. Short because a
    # live run holds the worker's deploys (AGENTS.md); the first fill is run by hand with more.
    images_run_budget_minutes: int = Field(default=60, ge=1, alias="IMAGES_RUN_BUDGET_MINUTES")
    # Ages and the judgement on them (NEU-3107, IM-3, IM-7, spec §6.2). The bucket deletes a file
    # at 150 days, so the job renews at 120, at most this many a run (the first fill comes due on
    # one day; 20000 spreads it over about 8, before the 135-day check), and the run fails when
    # a file the catalog names is older than 135. The coverage check ships at 0, which never
    # fails, until the first fill is done; the validation ticket (NEU-3108) sets it to 0.99.
    images_renew_after_days: int = Field(default=120, ge=0, alias="IMAGES_RENEW_AFTER_DAYS")
    images_max_renewals_per_run: int = Field(
        default=20000, ge=0, alias="IMAGES_MAX_RENEWALS_PER_RUN"
    )
    images_min_coverage: float = Field(default=0.0, ge=0, alias="IMAGES_MIN_COVERAGE")
    images_max_age_days: int = Field(default=135, ge=0, alias="IMAGES_MAX_AGE_DAYS")

    session_cookie_name: str = Field(default="upmovies_session", alias="SESSION_COOKIE_NAME")
    csrf_cookie_name: str = Field(default="csrf_token", alias="CSRF_COOKIE_NAME")
    session_ttl_days: int = Field(default=30, alias="SESSION_TTL_DAYS")
    cookie_secure: bool = Field(default=True, alias="COOKIE_SECURE")
    cookie_samesite: str = Field(default="lax", alias="COOKIE_SAMESITE")
    cookie_domain: str | None = Field(default=None, alias="COOKIE_DOMAIN")

    login_lockout_threshold: int = Field(default=5, alias="LOGIN_LOCKOUT_THRESHOLD")
    login_lockout_window_minutes: int = Field(default=15, alias="LOGIN_LOCKOUT_WINDOW_MINUTES")
    # How long an account stays pending deletion before the purge may remove it (AM-13,
    # ADR-0030). Read once, at the request, to compute the date stored on the account; changing
    # it moves no date already told to an owner. At least a day, because a grace period of
    # zero is the immediate delete this replaced. The frontend's delete copy quotes the same
    # number from its own constant, so the two move together. The legal copy promises removal
    # within 30 days, which bounds this at about 28 (14 plus one purge interval today).
    account_deletion_grace_days: int = Field(default=14, ge=1, alias="ACCOUNT_DELETION_GRACE_DAYS")
    # How many days after signup an account that never verified its address is purged (FT-22,
    # NEU-3474). Only the purge job reads it. The privacy policy gives the number (NEU-3475), so
    # the two move together.
    unverified_purge_days: int = Field(default=30, ge=1, alias="UNVERIFIED_PURGE_DAYS")

    # Per-IP token buckets for the anonymous surface (D-19, NEU-1344). Each is the raw
    # `"<capacity>/<refill_per_minute>"` string the bucket is built from; `app.rate_limit`
    # parses it and a boot-time check refuses a malformed one, in the manner of every other
    # config fault here. The numbers are *not* duplicated in that module — unlike the
    # retrieval constants above, which mirror their module's defaults — because a limit with
    # no configured value is a route with no limit, and there is nothing sensible to fall back
    # to. `capacity` is the burst a single address may spend at once; `refill_per_minute` is
    # the sustained rate underneath it, so `"5/0.083"` reads as "five now, five an hour".
    #
    # Two buckets are registered ahead of the routes that will use them — `import` is M3 and
    # `ics` is M7 — because of the Coolify gotcha in `AGENTS.md`: a variable absent from the
    # deployment at first deploy is one somebody has to add by hand later.
    rate_limit_enabled: bool = Field(default=True, alias="RATE_LIMIT_ENABLED")
    # The public bucket ships wired but inert, and it is the only one that does. Until the
    # Worker signs its requests (NEU-1389) every server-rendered page arrives from a handful
    # of Cloudflare egress IPs, so a live `public` bucket would throttle the whole anonymous
    # site through them. Rollout order is spec §5: deploy this, deploy the Worker, then flip
    # this flag in the Coolify UI.
    rate_limit_public_enabled: bool = Field(default=False, alias="RATE_LIMIT_PUBLIC_ENABLED")
    rate_limit_signup: str = Field(default="5/0.083", alias="RATE_LIMIT_SIGNUP")
    # Wider than the rest, and on top of the per-email lockout above rather than instead of
    # it: the two answer different questions — that one counts failures against one address,
    # this one counts requests from one host — and a household or an office behind one NAT is
    # a legitimate source of a good many logins.
    rate_limit_login: str = Field(default="20/1.33", alias="RATE_LIMIT_LOGIN")
    # Password reset, verification re-send, email-change request: the three routes that put a
    # message in somebody else's inbox, so the limit is really a bound on how much mail an
    # anonymous caller can make this service send.
    rate_limit_auth_request: str = Field(default="5/0.083", alias="RATE_LIMIT_AUTH_REQUEST")
    rate_limit_import: str = Field(default="6/0.1", alias="RATE_LIMIT_IMPORT")
    rate_limit_public: str = Field(default="240/120", alias="RATE_LIMIT_PUBLIC")
    rate_limit_ics: str = Field(default="30/30", alias="RATE_LIMIT_ICS")
    # The digest's one-click unsubscribe (DC-10). **Wide on purpose**: the RFC 8058 POST comes
    # from the mailbox provider's own servers, a small shared pool of addresses, so every Gmail
    # reader who presses Unsubscribe draws on the same few buckets — and a 429 there is an
    # unsubscribe silently dropped, a reader still mailed, and a spam complaint. The tokens are
    # 256-bit, so the bucket guards the database against a flood, not against guessing.
    rate_limit_digest_unsubscribe: str = Field(
        default="300/300", alias="RATE_LIMIT_DIGEST_UNSUBSCRIBE"
    )
    # The data export (AM-10, NEU-2603). Signed in and password-confirmed, so this is not a
    # guard against strangers: it bounds how often one caller can make the API assemble every
    # row an account owns. Three at once, then one every five minutes (`0.2` a minute).
    rate_limit_export: str = Field(default="3/0.2", alias="RATE_LIMIT_EXPORT")
    # The visitor waitlist join (WL-9). The same as `signup` and for the same reason: it is
    # an anonymous write behind a bot check, and nobody joins a waitlist more than once.
    rate_limit_waitlist: str = Field(default="5/0.083", alias="RATE_LIMIT_WAITLIST")
    # The waitlist's remove link (WL-13). Wide for `digest_unsubscribe`'s reason: the launch
    # notice goes to the whole list at once, and mailbox providers POST its one-click link from
    # a few shared servers, so a tight bucket would drop removals a holder asked for. The tokens
    # are 256-bit, so the bucket guards the database against a flood, not against guessing.
    rate_limit_waitlist_remove: str = Field(default="300/300", alias="RATE_LIMIT_WAITLIST_REMOVE")
    # Opening a Checkout session. Each call is one to Stripe's API, whose own limit the webhook
    # shares. Ten at once, then ten an hour: room to compare the
    # plans and come back, and for a household behind one address.
    rate_limit_checkout: str = Field(default="10/0.167", alias="RATE_LIMIT_CHECKOUT")
    # The secret the SSR Worker signs its API calls with (`X-Backlotter-Origin`), which is what
    # lets it name the visitor it is rendering for instead of being metered as one caller.
    # `None` by default — and an unset secret means the header is ignored entirely, never that
    # a signed request is refused, so this deploying before the Worker sibling costs nothing.
    # The header is scrubbed from Bugsink events (`telemetry.event_scrubber`, NEU-2274).
    ssr_origin_secret: SecretStr | None = Field(default=None, alias="SSR_ORIGIN_SECRET")

    # Cloudflare Turnstile's server-side secret (D-18, M1) — the whole of what stops `POST
    # /auth/signup` being a script's endpoint now that an invite code is no longer required.
    #
    # Empty by default, and empty means signup is **refused** rather than unguarded. That is
    # the opposite of the call `MAIL_PROVIDER` makes above, deliberately: a forgotten mail
    # provider sends nothing, which is recoverable and loud in the log, while a forgotten
    # secret that failed open would take real signups from real people the whole time it went
    # unnoticed — they look exactly like the legitimate ones, and there is no undo. A deploy
    # that has not set the Coolify variable yet (spec §7) refuses signups for those minutes;
    # `app/turnstile.py` argues the direction, `deps.get_turnstile` serves the 503.
    #
    # `dev-bypass` is the one value that verifies without calling Cloudflare, for local work
    # and the suite, which have no site key and are forbidden the live network anyway.
    turnstile_secret: SecretStr = Field(default=SecretStr(""), alias="TURNSTILE_SECRET")
    # The rollback switch for open signup (D-18). False does not close signup — it restores
    # the invite requirement, which is what "rolling back" this change means: the state the
    # route was in before, with the comped-invite path still working and Turnstile still
    # verified. Closing signup outright is not offered here, because the failure this exists
    # to answer is "the open door is being abused", and an admin who can still issue invites
    # can still let people in while it is shut.
    signup_open: bool = Field(default=True, alias="SIGNUP_OPEN")
    # Whether a visitor without an invite may join the waitlist (WL-16). Independent of
    # `SIGNUP_OPEN`: signup can reopen while the waitlist stays, and billing can close the
    # waitlist while signup is still invite-only. False means the join routes refuse
    # (`403 waitlist_closed`; `POST /waitlist` today, `PUT /me/waitlist` from M3) and no join
    # control renders; existing entries, their removal and the admin page are untouched. True
    # by default because open is the state every deployment runs in until billing ships, so
    # nothing has to be set by hand in Coolify. `GET /auth/signup-policy` reports it.
    waitlist_open: bool = Field(default=True, alias="WAITLIST_OPEN")
    # The follow limit (FT-3, FT-6, ADR-0039): how many of a free account's follows are live.
    # One number across all four kinds. An entitled account has no limit. Read on every read of
    # one account's follows (`follow_queries.live_follows`), so a change takes effect at the
    # next deploy with nothing to migrate: lowering it makes follows dormant on existing free
    # accounts, raising it makes dormant ones live. At least 1, because 0 would be a free
    # account that can follow nothing, which is the locked account ADR-0039 removed.
    free_follow_limit: int = Field(default=5, ge=1, alias="FREE_FOLLOW_LIMIT")

    # Selling the subscription through Stripe (SB-16, ADR-0038). Off by default, which is every
    # deployment until launch: off hides `/subscribe` and refuses a checkout or portal session,
    # and the webhook works either way. `GET /auth/signup-policy` reports it. On, the four
    # `STRIPE_*` settings below and `SUPPORT_EMAIL` are required, and boot refuses without them
    # (`billing.gateway.validate_billing_configuration`).
    billing_enabled: bool = Field(default=False, alias="BILLING_ENABLED")
    stripe_secret_key: SecretStr | None = Field(default=None, alias="STRIPE_SECRET_KEY")
    # The webhook endpoint's own signing secret, from Stripe's dashboard. Not the API key.
    stripe_webhook_secret: SecretStr | None = Field(default=None, alias="STRIPE_WEBHOOK_SECRET")
    # The two plans' Stripe Price IDs (SB-2). What a plan costs is the Price object's, so a new
    # figure is a new ID here and no code change.
    stripe_price_monthly: str = Field(default="", alias="STRIPE_PRICE_MONTHLY")
    stripe_price_annual: str = Field(default="", alias="STRIPE_PRICE_ANNUAL")
    # How long access outlives the first failed charge (SB-11). Stripe's own retry policy is set
    # to one week, so change the two together. 0 ends access at the failure.
    billing_grace_days: int = Field(default=7, ge=0, alias="BILLING_GRACE_DAYS")
    # How many days before a renewal the subscriber is mailed about it (SB-20). State laws leave
    # 30 as the one lawful value for an annual renewal (SB-21), and a monthly subscriber's yearly
    # notice (SB-22) goes at the same distance. Only the purge job reads these.
    renewal_notice_days_annual: int = Field(default=30, ge=1, alias="RENEWAL_NOTICE_DAYS_ANNUAL")
    renewal_notice_days_monthly: int = Field(default=7, ge=1, alias="RENEWAL_NOTICE_DAYS_MONTHLY")

    # Transactional mail (D-30, M1). `noop` by default, and the default is the interesting
    # part: every deploy that exists today has no Resend account, so defaulting to `resend`
    # would fail each of their boots the moment this merges, for a capability none of them
    # uses yet. The cost of the safe default is a production container that silently sends
    # nothing if `MAIL_PROVIDER` is forgotten — which is why `mail.noop` logs every send at
    # INFO naming the recipient and the provider, so "forgotten" is visible in the log stream
    # instead of only in a support ticket.
    mail_provider: MailProvider = Field(default="noop", alias="MAIL_PROVIDER")
    # The envelope sender, in either the bare `a@b.c` or the `Name <a@b.c>` form. Empty by
    # default rather than carrying an invented address: a plausible-looking default is one
    # nobody notices is wrong until mail bounces, whereas empty is refused at boot for any
    # provider that actually transmits (`mail.gateway.validate_mail_configuration`).
    mail_from: str = Field(default="", alias="MAIL_FROM")
    # Where a reader's reply lands, in either of `MAIL_FROM`'s two forms (NEU-1534). Exists
    # because the sender is a sending-only address: without it, hitting reply on any mail the
    # app sends bounces. Optional, unlike `MAIL_FROM`: empty puts no reply-to on the wire,
    # which is the behaviour before it existed, so a deploy without it is not worth a failed
    # boot — whereas a value that is set but is not an address is refused at boot for any
    # provider that transmits (`mail.gateway.validate_mail_configuration`).
    mail_reply_to: str = Field(default="", alias="MAIL_REPLY_TO")
    # The address a paying customer writes to (SB-19), in either of `MAIL_FROM`'s two forms: the
    # reply-to of the billing mails, in place of `MAIL_REPLY_TO`, and the address the renewal
    # notice names. Checked at boot as `MAIL_REPLY_TO` is, and required with `BILLING_ENABLED`
    # (`billing.gateway.validate_billing_configuration`). The site gives the same address from a
    # constant of its own (`frontend/src/lib/support.ts`): change both together.
    support_email: str = Field(default="", alias="SUPPORT_EMAIL")
    # Optional, deliberately unlike ADMIN_TOKEN above and for the same reason the two
    # non-Anthropic LLM keys are: requiring it would break every deploy that is not sending
    # mail. Boot-time validation is what makes optional safe — it asserts a credential exists
    # for the *configured* provider, at startup.
    resend_api_key: SecretStr | None = Field(default=None, alias="RESEND_API_KEY")
    # What mail templates call the product. A setting rather than a constant in the template
    # because every template needs it and the name is the one thing in them that is a property
    # of the deployment: a staging environment sending mail that calls itself the production
    # product is how a test send gets mistaken for a real one.
    product_name: str = Field(default="Backlotter", alias="PRODUCT_NAME")
    # How long an emailed verification link stays good (M1). A day is long enough to survive a
    # mail that lands overnight and short enough that a forwarded mail is not a standing key to
    # the account. The value is also mail *copy* — the template tells the reader how long they
    # have — so the two cannot drift: `verification_service` passes this into the context.
    verify_token_ttl_hours: int = Field(default=24, ge=1, alias="VERIFY_TOKEN_TTL_HOURS")
    # How long an emailed password-reset link stays good (M1). Deliberately much shorter than
    # the verification window above, because the two links are not worth the same: a spent
    # verification token stamps a column, a spent reset token *is* the account — it sets the
    # password and drops every session. An hour is the window someone who just asked for the
    # mail actually needs. Like the value above, this is also mail copy, so `reset_service`
    # passes it into the template context rather than letting the two drift.
    reset_token_ttl_hours: int = Field(default=1, ge=1, alias="RESET_TOKEN_TTL_HOURS")
    # How long an emailed email-change confirmation stays good (M1). An hour, matching the
    # reset window rather than the verification one, because this token is reset-grade and not
    # verify-grade: a spent verification token stamps a column, whereas spending this one moves
    # the address the account signs in and recovers with — after which whoever holds the new
    # inbox can take the password too. The flow is also synchronous by nature, so the short
    # window costs a legitimate user one more click and denies a mistyped address a standing
    # key. Mail copy as well as policy, so `email_change_service` passes it into the context.
    email_change_token_ttl_hours: int = Field(default=1, ge=1, alias="EMAIL_CHANGE_TOKEN_TTL_HOURS")

    @property
    def cors_allowed_origins(self) -> list[str]:
        return [o.strip() for o in self.cors_allowed_origins_raw.split(",") if o.strip()]

    @property
    def tmdb_excluded_statuses(self) -> frozenset[str]:
        return frozenset(s.strip() for s in self.tmdb_excluded_statuses_raw.split(",") if s.strip())


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
