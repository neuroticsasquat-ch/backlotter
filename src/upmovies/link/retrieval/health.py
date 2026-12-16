"""Per-run retrieval health: the tally, the one row it becomes, and the hard-breach rule.

Counted over **every** story retrieval ran over, not just the ones that produced a link.
That denominator is the whole point — the zero-candidate majority (ADR-0009) is invisible
to `ingest.link_retrieval_probe` by design, and it is precisely the population a retrieval
bug shows up in.

**One shape across the rollout.** The shadow observer wrote this same row while the roster
still decided, which is what let the shadow period and the live stage be read against each
other. That is why the row lived here rather than in `link/shadow.py` — M4 deleted that
module with the rest of the roster path (NEU-1004), and the health row survived it to feed
the hard-breach guard (NEU-1002).

**The write never raises.** A telemetry row is not worth failing a run whose stories are
already decided, and those decisions are final — `link` is lossy, so a run failed after the
fact would re-run over an empty backlog and change nothing.

**`hard_breach_error` is the other half** — the hard tier of ADR-0010's two-tier guard, and
the replacement for the cache read/write ratio alerting the project brief mandated. It reads
the same tally the row is written from and says whether the run should finalize `failed`,
which is what makes `run_daily` abort and ping its Uptime Kuma deadman `status=down` — the
pipeline's only alerting channel, since Sentry is initialized in `main.py` alone. Pure, and
separate from the row: a health write that failed must not also disarm the guard.
"""

import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.ingest.health_window import earlier_rows
from upmovies.ingest.models import RunRetrievalHealth
from upmovies.link.retrieval.select import CandidateSet

log = logging.getLogger(__name__)

SessionFactory = Callable[[], AsyncSession]

# The hard-breach constants (NEU-1002, design spec §5.3). `config.Settings` carries the same
# values so they can be moved without a deploy; a test pins the pair together, exactly as
# it does for T and K — `config` cannot import this package, `retrieval/index.py` reading
# settings would make it a cycle.
#
# **The threshold is a collapse detector, not a drift detector.** It has to clear the observed
# rate by a wide margin *and* sit below what a mis-set T would produce — the failure ADR-0010
# names, an index that built empty or a normalization regression silently rejecting the
# backlog, in a lossy stage, permanently. Drift is the soft tier's job, below.
#
# **Retuned 0.25 → 0.10 at NEU-1088** (spec §5.13), because the second half of that pair had
# gone slack. Zero-candidate *falls* as the catalog grows, so a mis-set T's rate falls with
# it: T=0.6 produced 32.6% when 0.25 was set and 25.6% at that retune, leaving the old ceiling
# clearing it by 0.6pp — inside ordinary run-to-run movement.
#
# **Left at 0.10 at NEU-1135, and the decay has not stopped.** T=0.6 now measures **18.4%**,
# so the ceiling clears the rate it must catch by 8.4pp where NEU-1088 left it 15.6pp. On the
# other half the margin has widened: the observed rate at T=0.5 is 0.2%, making 0.10 ~50x it,
# against 20x before. That asymmetry is the same one that forced the last retune, running in
# the same direction. **Not retuned here** — NEU-1135's scope is T, K and the warn rate, and
# 8.4pp is still a real margin — but it is the constant most likely to want the fourth pass's
# attention, so re-measure it there rather than inherit it. Still deliberately loose for now:
# `run_daily` is fail-fast, so a false breach publishes no summaries at all that day.
#
# **Re-measured at NEU-2742: the mis-set-T half no longer holds, and 0.10 is held anyway.**
# On the post-cast catalog T=0.6 produces 2.3% zero-candidate and even T=1.0 only 4.1%, so no
# threshold at all would trip this ceiling now; it catches an index that broke outright, and
# nothing subtler. Tuning it down to catch T=0.6 means a ceiling near 2%, 0.3pp under the
# rate it must catch, and a hard breach fails the daily chain: one zero-candidate story in a
# 50-story run is already 2%. A mis-set T shows far more clearly as a collapsed mean offered
# set (61.8 → 6.7), which is a different guard, not a different constant. That guard is
# `MIN_MEAN_CANDIDATES`, below (NEU-2780); this ceiling stays for an index that broke outright.
MAX_ZERO_CANDIDATE_RATE = 0.10

# The hard tier's second check (NEU-2780, ADR-0010): a run whose **mean offered set** falls
# under this floor fails, as a zero-candidate breach does. Mirrored in `config.Settings` and
# pinned by the same test as the constants above.
#
# **This is what catches a mis-set T now.** A T one step too high leaves almost every story
# with *some* candidate, so the zero-candidate rate barely moves (2.3% at T=0.6), but it cuts
# the set each story is offered ninefold: 61.8 → 6.7 uncapped on NEU-2742's 21-day current-
# traffic grid, and T=1.0 gives 4.4. The capped mean at K=47 can only be lower still.
#
# **Calibrated at 20, about half the lowest healthy run and three times a mis-set T.** All 110
# runs with 50+ stories from 2026-08-17 to 2026-12-04 recorded a mean of 36.3 to 42.4 in
# `ingest.run_retrieval_health`, and the 22 since 2026-11-13 never went under 39.3. 20 clears
# the lowest of them by 16 candidates and T=0.6's 6.7 by 13.
#
# **It decays the other way from the ceiling, and slowly.** A mis-set T's mean *rises* as the
# catalog grows, so the margin above it shrinks with each tranche: re-measure it at every T/K
# pass alongside the ceiling. The healthy side is held up by K, not by the catalog — a capped
# mean cannot exceed K — so **lowering K below about 25 trips this floor** (K=20 replays to a
# 19.7 mean): move the floor with it. Before the cast tranche the healthy mean was 9–10
# (2026-08-03 to 08-10), which is the catalog this floor would not have fitted.
#
# The lowest *acceptable* mean, not the first breaching one: a mean exactly at the floor
# passes, so 0.0 disarms the check from env, as 1.0 does the ceiling.
MIN_MEAN_CANDIDATES = 20.0

# The soft tier's constant (NEU-1088 §3.6, ADR-0010). Mirrored in `config.Settings` and pinned
# by the same test as the pair above.
#
# **This one warns; it does not fail the run.** Saturation is drift — the signal that says
# *retune*, not *outage* — and `run_daily` is fail-fast, so a hard tier here would publish no
# summaries at all on a day when nothing was actually broken.
#
# **Calibrated against the floor at the chosen K**, at roughly 2.6–2.8x it: 1.8% at K=35
# (NEU-1088), 1.89% at K=47 (NEU-1135), both under 5%. Not against the spread of live readings,
# which would make it a warn rate that never fires.
#
# **Re-derived at NEU-2742: 0.05 → 0.18.** The cast tranche did what the last pass predicted:
# saturation at K=47 went to 54–60% and breached on every one of 91 runs, which made the tier
# noise nobody acted on. At the new K=119 the floor is **6.7%** on the 21-day current-traffic
# grid (6.5–7.3% across the four windows), and 0.18 is 2.7x it. The grid can be read as an
# estimate of the live rate, not a lower bound: replayed at K=47 it gave 60.2% where production
# recorded 59.5–60.4%.
#
# **What a breach means has narrowed.** At K=47, 60% of stories saturated while about 1% of
# picks sat past the cap; most of what the cap discards is collision noise at the 0.5 floor.
# So a breach here schedules the next pass, which is its job, but it is not a measure of links
# lost. The pick-rank tail `scripts/tune_retrieval.py` prints is the better read of that.
#
# **Do not extrapolate a breach linearly.** Saturation is the fraction of stories whose
# candidate set exceeds a fixed K, a tail quantity against a fixed threshold, so it climbs
# faster than the catalog does once the bulk of the distribution approaches K: 1.89% to 60%
# on a 3.6x catalog at fixed K=47.
#
# **Re-derived at NEU-2779: 0.18 → 0.75, and the 2.7x rule is retired.** Ranking placeholder
# titles first among tied scores (`select.py`) brought every pick back inside K=47: the
# deepest in any of the four windows is rank 43. So K went back to 47, and at K=47 saturation
# is 59.8–63.9% by design. What the cap discards now is coincidental matches at the 0.5 floor,
# which the tie-break sorts behind the picks. No 2.7x margin exists over a 60% floor. 0.75 is
# 15pp over the 21-day current-traffic reading (60.2%) and 11pp over the highest window
# (63.9%), so it fires once the floor block has grown enough to want another pass. It is a
# drift alarm on set size, not a count of links lost: the pick-rank tail is that.
SATURATION_WARN_RATE = 0.75

# The minimum denominator, mirroring `total_failure_error`'s refusal to let a thin backlog
# fail the chain daily. A rate over a handful of stories is noise: a quiet day whose four
# stories all miss is indistinguishable from a collapse, and treating it as one would abort
# the daily chain for a news lull. 50 sits far below an ordinary run's pending set (~2,300
# stories a day are retained) and far above the level where one story moves the rate. Read by
# both tiers: a soft tier that cries drift on a quiet day's four stories is one nobody believes
# on the day the drift is real.
MIN_STORIES_FOR_BREACH = 50


@asynccontextmanager
async def _owned_session(session_factory: SessionFactory) -> AsyncIterator[AsyncSession]:
    async with session_factory() as s:
        yield s


@dataclass
class RetrievalTally:
    """The per-run aggregates, accumulated over every story retrieval ran over.

    Kept as counters rather than derived from the probe rows because those hold only the
    roster-linked minority — the zero-candidate stories that dominate the rate are absent
    from that table by design."""

    stories_retrieved: int = 0
    zero_candidate_stories: int = 0
    saturated_stories: int = 0
    candidates_offered: int = 0

    def add(self, candidates: CandidateSet) -> None:
        """Fold one story's retrieval result into the run's totals."""
        self.stories_retrieved += 1
        self.candidates_offered += len(candidates.candidates)
        if candidates.is_empty:
            self.zero_candidate_stories += 1
        if candidates.saturated:
            self.saturated_stories += 1

    @property
    def mean_candidates(self) -> float | None:
        """Mean offered-set size per story, or None when there were no stories.

        None rather than 0.0: with no denominator, a zero would read as "every story got
        zero candidates", which is the alarm this number exists to raise."""
        if not self.stories_retrieved:
            return None
        return self.candidates_offered / self.stories_retrieved

    @property
    def saturation_rate(self) -> float | None:
        """The share of stories the cap truncated, or None with no denominator.

        The soft tier's input, and the number `saturated_stories` alone cannot give: the
        count rises with traffic volume, and it is the *rate* that says whether K still fits
        the catalog."""
        if not self.stories_retrieved:
            return None
        return self.saturated_stories / self.stories_retrieved

    @property
    def zero_candidate_rate(self) -> float | None:
        """The share of stories no film was retrieved for, or None with no denominator.

        None for the same reason `mean_candidates` is: a run with nothing pending has no
        rate, and neither 0.0 ("perfectly healthy") nor 1.0 ("total collapse") is a
        defensible stand-in for one."""
        if not self.stories_retrieved:
            return None
        return self.zero_candidate_stories / self.stories_retrieved


def hard_breach_error(
    tally: RetrievalTally,
    *,
    max_zero_candidate_rate: float = MAX_ZERO_CANDIDATE_RATE,
    min_mean_candidates: float = MIN_MEAN_CANDIDATES,
    min_stories: int = MIN_STORIES_FOR_BREACH,
) -> str | None:
    """Describe the run's retrieval-health breach, or None when there is none.

    Two checks, either of which breaches, and the message names each that fired: the
    zero-candidate ceiling, for an index that broke outright, and the mean offered-set floor,
    for a retrieval that still finds *something* for nearly every story but far too little —
    a mis-set T (NEU-2780). A broken index trips both.

    Pure, and shaped like `total_failure_error` on purpose — both return a message a pipeline
    joins into the run's `error` — but deliberately *not* folded into it. `StageCounts` asks
    "did the stage produce nothing at all", a rule with no denominator and no rate; this asks
    whether a stage that produced plenty produced the wrong *kind* of nothing. Failing a run
    on a rate is the departure ADR-0010 accepted, and it is scoped here so `total_failure`
    keeps guarding model availability on its own narrow terms (spec §8).

    Two ways not to fire, both load-bearing. Below `min_stories` the rate is noise and is
    never read — the minimum-denominator rule. And `max_zero_candidate_rate` is the highest
    *acceptable* rate rather than the first breaching one, so 1.0 disarms the guard outright,
    which is what makes it retunable from env in an incident rather than by a deploy. The
    floor mirrors it: `min_mean_candidates` is the lowest acceptable mean, so 0.0 disarms
    that check."""
    rate = tally.zero_candidate_rate
    mean = tally.mean_candidates
    if rate is None or mean is None or tally.stories_retrieved < min_stories:
        return None
    clauses = []
    if rate > max_zero_candidate_rate:
        clauses.append(
            f"{tally.zero_candidate_stories} of {tally.stories_retrieved} stories had no "
            f"candidates ({rate:.1%}, over the {max_zero_candidate_rate:.1%} ceiling)"
        )
    if mean < min_mean_candidates:
        clauses.append(
            f"the mean offered set was {mean:.1f} candidates over "
            f"{tally.stories_retrieved} stories (under the {min_mean_candidates:.1f} floor)"
        )
    if not clauses:
        return None
    return "retrieval health breach: " + "; ".join(clauses)


def soft_breach_note(
    tally: RetrievalTally,
    *,
    warn_rate: float = SATURATION_WARN_RATE,
    min_stories: int = MIN_STORIES_FOR_BREACH,
) -> str | None:
    """Describe the run's cap-saturation drift, or None when there is none.

    Shaped like `hard_breach_error` and deliberately *not* one. That function's return value
    is joined into the run's `error`, and anything landing there finalizes the run `failed`;
    this one returns a clause for the run's **detail** line, which is durable on `/admin/runs`
    and costs nothing when it is wrong. The difference is ADR-0010's doctrine: the hard tier
    catches collapse, the soft tier catches drift, and rising saturation is drift by
    definition — the signal that says *retune*, not *outage*. `run_daily` being fail-fast is
    what makes that distinction expensive to get wrong in the other direction.

    Silent when healthy, rather than reassuring. The detail line is read at a glance, and a
    clause present on every run is one the eye stops seeing.

    The same two escapes as the hard tier, for the same reasons: below `min_stories` the rate
    is noise, and `warn_rate` is the highest *acceptable* rate rather than the first warning
    one, so 1.0 switches the tier off from env rather than by a deploy."""
    rate = tally.saturation_rate
    if rate is None or tally.stories_retrieved < min_stories:
        return None
    if rate <= warn_rate:
        return None
    return (
        f"cap saturation {tally.saturated_stories}/{tally.stories_retrieved} "
        f"({rate:.1%}, over the {warn_rate:.1%} warn rate)"
    )


@dataclass(frozen=True)
class WindowedTally:
    """The tally both tiers judge, and how many link runs it spans: this run's own alone when
    it reached the minimum, otherwise this run's and the earlier runs' the window took."""

    tally: RetrievalTally
    runs: int


async def trailing_tally(
    session_factory: SessionFactory,
    *,
    run_id: UUID,
    tally: RetrievalTally,
    min_stories: int = MIN_STORIES_FOR_BREACH,
) -> WindowedTally:
    """This run's tally, widened over the earlier runs' rows until it holds `min_stories`
    (NEU-3057, `ingest/health_window.py`). An hourly run brings about 10 stories, under the
    minimum, so judged alone it would never be judged at all.

    A failed read is logged and leaves this run judged alone, which under the minimum means not
    judged: a telemetry read is not worth failing a run whose stories are decided."""
    try:
        rows = await earlier_rows(
            session_factory,
            RunRetrievalHealth,
            stories=lambda row: row.stories_retrieved,
            run_id=run_id,
            have=tally.stories_retrieved,
            need=min_stories,
        )
    except Exception:
        log.exception("reading the retrieval health window failed")
        return WindowedTally(tally, 1)
    widened = RetrievalTally(
        stories_retrieved=tally.stories_retrieved,
        zero_candidate_stories=tally.zero_candidate_stories,
        saturated_stories=tally.saturated_stories,
        candidates_offered=tally.candidates_offered,
    )
    for taken in rows:
        row = taken.row
        widened.stories_retrieved += taken.of(row.stories_retrieved)
        widened.zero_candidate_stories += taken.of(row.zero_candidate_stories)
        widened.saturated_stories += taken.of(row.saturated_stories)
        # The row keeps the mean, not the sum; the product gives the sum back.
        widened.candidates_offered += taken.of(
            round((row.mean_candidates or 0.0) * row.stories_retrieved)
        )
    return WindowedTally(widened, 1 + len(rows))


async def record_retrieval_health(
    session_factory: SessionFactory,
    *,
    run_id: UUID,
    tally: RetrievalTally,
    soft_breach: bool = False,
) -> None:
    """Write the run's aggregate row. Logs and returns on failure; never raises.

    Written once at the end of the link stage rather than incremented per batch: the row is
    a whole-run rate, and a partial one would understate the denominator it is read against.
    Written even when the run had nothing pending, so that a *missing* row keeps its own
    meaning — retrieval did not run at all.

    `soft_breach` is passed in rather than recomputed from `tally` here. The caller already
    holds the clause it puts on the run's detail line, and deriving the flag a second time
    would let the row and that line disagree about the same run — the threshold is a setting,
    so "recompute with the defaults" is not the same question."""
    try:
        async with _owned_session(session_factory) as s:
            s.add(
                RunRetrievalHealth(
                    run_id=run_id,
                    stories_retrieved=tally.stories_retrieved,
                    zero_candidate_stories=tally.zero_candidate_stories,
                    saturated_stories=tally.saturated_stories,
                    mean_candidates=tally.mean_candidates,
                    soft_breach=soft_breach,
                )
            )
            await s.commit()
        log.info(
            "retrieval health: stories=%d zero_candidate=%d saturated=%d mean_candidates=%s "
            "soft_breach=%s",
            tally.stories_retrieved,
            tally.zero_candidate_stories,
            tally.saturated_stories,
            tally.mean_candidates,
            soft_breach,
        )
    except Exception:
        log.exception("recording retrieval health failed")
