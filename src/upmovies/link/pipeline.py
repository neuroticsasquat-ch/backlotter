"""The `link` pipeline (Stage 1 → Stage 2): select recent pending stories and link them
in batches, then cluster each film's unclustered linked stories into events. Idempotent —
only touches `pending` stories inside the recency window; re-runs with nothing pending are
a no-op. One batch's failure never rolls back others.

Both the hourly and the daily job run it (NEU-3057, ADR-0036). The daily run passes
`recheck=True`, which first reopens the rejections whose candidates have gained a film
(`link/recheck.py`), so they are judged with the rest of the pending stories. An hourly run
holds about 10 stories, so the health checks judge it over a trailing window of link runs
(`ingest/health_window.py`)."""

import logging
import random
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from uuid import UUID

from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.config import LinkArrangement, RuleMode
from upmovies.ingest.models import RunRuleVerdictHealth
from upmovies.ingest.runs import (
    StageCounts,
    finalize_run,
    record_llm_calls,
    record_llm_usage,
    record_progress,
    total_failure_error,
)
from upmovies.ingest.tmdb.client import TMDBClient
from upmovies.link import classifier_health
from upmovies.link.arrangement import IDENTITY_CLUSTER_NEWS
from upmovies.link.classifier_health import ClassifierTally
from upmovies.link.cluster import cluster_film_events
from upmovies.link.linker import (
    NO_DECISION_NOTE,
    StoryCandidates,
    apply_classifier_rejections,
    apply_rule_rejections,
    link_retrieval_story_batch,
    reject_zero_candidate_stories,
    story_dek,
)
from upmovies.link.ml_client import MLServiceClient, MLServiceError
from upmovies.link.premodel import load_seed_credits, load_tmdb_ids, story_row
from upmovies.link.recheck import reopen_rechecked
from upmovies.link.resolve.org_pipeline import run_org_resolution
from upmovies.link.resolve.pipeline import (
    DEFAULT_MENTIONS_PER_RUN,
    DEFAULT_RESOLVE_MODEL,
    ResolutionResult,
    run_resolution,
)
from upmovies.link.resolve.scoring import Thresholds
from upmovies.link.retrieval.health import (
    MAX_ZERO_CANDIDATE_RATE,
    MIN_MEAN_CANDIDATES,
    MIN_STORIES_FOR_BREACH,
    SATURATION_WARN_RATE,
    RetrievalTally,
    hard_breach_error,
    record_retrieval_health,
    soft_breach_note,
    trailing_tally,
)
from upmovies.link.retrieval.index import CandidateIndex, build_candidate_index
from upmovies.link.retrieval.select import (
    DEFAULT_CANDIDATE_LIMIT,
    DEFAULT_SCORE_THRESHOLD,
    CandidateSet,
    select_candidates,
)
from upmovies.link.rule import RuleVerdict, as_record, decide
from upmovies.link.rule_health import (
    AUDIT_HARD,
    AUDIT_MIN_AUDITED,
    AUDIT_RATE,
    AUDIT_SOFT,
    AUDIT_WINDOW,
    AuditBreach,
    RuleVerdictTally,
    audit_breach,
)
from upmovies.llm.types import CallLog, StageGateway, Usage
from upmovies.news.models import EventStory, Story

log = logging.getLogger(__name__)

SessionFactory = Callable[[], AsyncSession]


@dataclass
class LinkIngestResult:
    linked: int
    rejected: int


@asynccontextmanager
async def _owned_session(session_factory: SessionFactory) -> AsyncIterator[AsyncSession]:
    async with session_factory() as s:
        yield s


def _chunks(seq: Sequence[UUID], size: int) -> list[list[UUID]]:
    return [list(seq[i : i + size]) for i in range(0, len(seq), size)]


async def _link_stage_retrieval(
    *,
    session_factory: SessionFactory,
    gateway: StageGateway,
    run_id: UUID,
    model: str,
    index: CandidateIndex,
    pending_ids: Sequence[UUID],
    batch_size: int,
    floor: float,
    run_date: date,
    threshold: float,
    limit: int,
    tally: RetrievalTally,
    rule_reject_mode: RuleMode,
    rule_tally: RuleVerdictTally,
    rule_audit_rate: float,
    ml_client: MLServiceClient | None = None,
    classifier_tally: ClassifierTally | None = None,
) -> tuple[int, int, Usage, StageCounts]:
    """The link stage: retrieve per story, reject the ones with no candidates without a
    model call, and classify the rest against their own lists.

    Per-batch failure isolation, with one deliberate wrinkle: the zero-candidate rejects
    **commit before the classifier call** and are counted as committed straight away. No
    model decided them, so no model failure may take them back — which is what makes an
    outage's tally `0 processed / N failed` rather than a partial success (ADR-0009), and
    what the outage test in `test_pipeline_retrieval.py` pins.

    With the reject side in `shadow`, the rule's verdict is stored beside the model's on every
    story the model is about to decide, and folded into `rule_tally` with the model's once the
    batch commits. It changes no outcome.

    With the reject side `on` (NEU-2956), a story the rule rejects is written as a rule
    rejection and left out of the model's batch, committed before the call like the
    zero-candidate rejects and, like them, kept out of `StageCounts`. Undecided stories and
    rule links go to the model as in shadow: ADR-0033 closed the link side.

    In `on`, a random `rule_audit_rate` share of the rule rejections joins the model's batch
    anyway, as the audit sample (NEU-2957). Their verdict stands, already committed; the model's
    answer goes to `link_rule.audit` and is folded into `rule_tally` once the batch commits. An
    audit is not `processed` either, and none is at risk: a failed call loses only the answer.

    With an `ml_client`, the arrangement is `identity>cluster-news` (NEU-3047, D-3047.7): the
    inference service scores the stories retrieval found candidates for, the classifier
    rejections commit before the link call and stay out of `StageCounts` like the
    zero-candidate ones, the shadow verdicts are stored on the stories the classifier kept
    (read off the candidates as retrieved), and the identity link call is offered each kept
    story's ranker top k in the ranker's order. A service failure fails the batch, as a
    link-model failure does: its stories stay `pending` for the next run (D-3047.6)."""
    # One resolution for the whole stage: the provider is a property of the stage, not of a
    # batch, and resolving per batch would let a mid-run config change split one stage's rows
    # across two providers.
    client = gateway.for_stage("link")
    provider = gateway.provider_for("link")
    linked = classified_rejected = zero_candidate_rejected = rule_rejected_count = 0
    classifier_rejected_count = 0
    failed_stories = 0
    total_usage = Usage()
    for batch_ids in _chunks(pending_ids, batch_size):
        # Owned outside the try so a batch that fails *after* its call still records what
        # that call cost — both as an `llm_call` row and in the stage aggregate (NEU-975).
        calls = CallLog()
        # What is still at risk if this batch fails, decremented as work commits.
        at_risk = len(batch_ids)
        try:
            async with _owned_session(session_factory) as s:
                stories = (
                    (await s.execute(select(Story).where(Story.id.in_(batch_ids)))).scalars().all()
                )
                batch = [
                    StoryCandidates(
                        story=story,
                        candidates=_retrieve(index, story, threshold=threshold, limit=limit),
                    )
                    for story in stories
                ]
                for entry in batch:
                    tally.add(entry.candidates)

                no_candidates = [e.story for e in batch if e.candidates.is_empty]
                to_classify = [e for e in batch if not e.candidates.is_empty]
                if no_candidates:
                    rejected_here = reject_zero_candidate_stories(no_candidates)
                    # Counted into the *run row* — the stage really did dispose of these
                    # stories — but pointedly not into `StageCounts` below.
                    await record_progress(s, run_id, processed_delta=rejected_here)
                    await s.commit()
                    zero_candidate_rejected += rejected_here
                    at_risk -= rejected_here

                verdicts = _rule_verdicts(to_classify) if rule_reject_mode != "off" else []
                audited: set[UUID] = set()
                audit_entries: list[StoryCandidates] = []
                if rule_reject_mode == "on":
                    # The reject side cut over: a rule rejection skips the model. Committed
                    # before the call and kept out of `StageCounts`, as the zero-candidate
                    # rejects are, so no model failure takes it back and none is hidden by it.
                    rule_rejected = [(st, v) for st, v in verdicts if v.outcome == "reject"]
                    if rule_rejected:
                        rejected_here = apply_rule_rejections(rule_rejected)
                        await record_progress(s, run_id, processed_delta=rejected_here)
                        await s.commit()
                        rule_rejected_count += rejected_here
                        at_risk -= rejected_here
                        # The model never judged these, so they count on the rule's side and
                        # in no agreement figure.
                        for _, verdict in rule_rejected:
                            rule_tally.add(verdict, model_film_id=None, model_answered=False)
                        skipped = {st.id for st, _ in rule_rejected}
                        audited = _audit_sample(skipped, rule_audit_rate)
                        audit_entries = [e for e in to_classify if e.story.id in audited]
                        to_classify = [e for e in to_classify if e.story.id not in skipped]
                        verdicts = [(st, v) for st, v in verdicts if st.id not in skipped]

                if ml_client is not None and to_classify:
                    kept, classifier_rejected = await _pre_model_steps(
                        s, ml_client, to_classify, run_date=run_date
                    )
                    rejected_here = apply_classifier_rejections(classifier_rejected)
                    # Committed with every kept story's `news_score`, before the call, so no
                    # link-call failure takes a classifier rejection back.
                    await record_progress(s, run_id, processed_delta=rejected_here)
                    await s.commit()
                    classifier_rejected_count += rejected_here
                    at_risk -= rejected_here
                    if classifier_tally is not None:
                        retrieved = {e.story.id: e.candidates for e in to_classify}
                        classifier_tally.stories_scored += len(to_classify)
                        classifier_tally.classifier_rejections += rejected_here
                        classifier_tally.candidates_retrieved += sum(
                            len(retrieved[e.story.id].candidates) for e in kept
                        )
                        classifier_tally.candidates_offered += sum(
                            len(e.candidates.candidates) for e in kept
                        )
                    kept_ids = {e.story.id for e in kept}
                    verdicts = [(st, v) for st, v in verdicts if st.id in kept_ids]
                    to_classify = kept

                # Stored only now, after every commit above, so a model failure below rolls
                # the shadow verdicts back with the batch and the story is retried whole.
                shadowed = _store_shadow_verdicts(verdicts)

                result = await link_retrieval_story_batch(
                    client=client,
                    model=model,
                    batch=[*to_classify, *audit_entries],
                    floor=floor,
                    run_date=run_date,
                    calls=calls,
                    audited=audited,
                    identity=ml_client is not None,
                )
                # Read before the commit and counted after it: a batch that fails to commit is
                # retried whole next run, so its verdicts must not reach this run's row.
                decided = [
                    (verdict, story.film_id, story.link_note != NO_DECISION_NOTE)
                    for story, verdict in shadowed
                ]
                audits = [_audit_answer(e.story) for e in audit_entries]
                if to_classify or audit_entries:
                    await record_progress(
                        s, run_id, processed_delta=result.linked + result.rejected
                    )
                    await s.commit()
            for verdict, model_film_id, model_answered in decided:
                rule_tally.add(verdict, model_film_id=model_film_id, model_answered=model_answered)
            for model_film_id, model_answered in audits:
                rule_tally.add_audit(model_film_id=model_film_id, model_answered=model_answered)
            linked += result.linked
            classified_rejected += result.rejected
        except Exception:
            # `at_risk`, not the batch size: the zero-candidate rejects in this batch have
            # already committed, and logging them as failed would misreport the outage the
            # counters below describe correctly.
            log.exception("link batch of %d stories failed", at_risk)
            async with _owned_session(session_factory) as s:
                await record_progress(s, run_id, failed_delta=at_risk)
                await s.commit()
            failed_stories += at_risk
        finally:
            total_usage += calls.usage
            if calls.results:
                async with _owned_session(session_factory) as s:
                    await record_llm_calls(
                        s,
                        run_id,
                        stage="link",
                        provider=provider,
                        model=model,
                        results=calls.results,
                    )
                    await s.commit()
    return (
        linked,
        classified_rejected
        + zero_candidate_rejected
        + rule_rejected_count
        + classifier_rejected_count,
        total_usage,
        # **`processed` is classifier output only.** `total_failure` returns False the
        # instant `processed > 0`, so folding the zero-candidate rejects in here would let a
        # total Anthropic outage report ~30% processed, finalize the run `succeeded`, and let
        # the fail-fast daily chain proceed — while the stories the outage cost aged out of
        # the recency window unrecoverably, `link` being the repo's one lossy stage. The
        # rejects feed retrieval health instead, via `tally` (ADR-0009, NEU-999). The same holds
        # for rule rejections in `on` mode (rule-verdicts spec §4.9), and for classifier
        # rejections (NEU-3047): a service rejecting everything is not link-call output.
        StageCounts(processed=linked + classified_rejected, failed=failed_stories),
    )


async def _pre_model_steps(
    s: AsyncSession,
    client: MLServiceClient,
    batch: Sequence[StoryCandidates],
    *,
    run_date: date,
) -> tuple[list[StoryCandidates], list[Story]]:
    """Ask the inference service about a batch (NEU-3047, D-3047.2, D-3047.7): write every
    story's `news_score`, and return the stories the classifier keeps, each with its candidates
    cut to the ranker's top k in the ranker's order, and the stories it rejects.

    The candidates' credits are read as they stand now, the tmdb ids beside them, and the rows
    are built by `premodel.story_row`, which the spike's export calls too. Raises
    `MLServiceError` when the service fails or ranks none of a kept story's candidates: the
    batch fails, loudly, and no story is decided."""
    film_ids = {c.film.film_id for e in batch for c in e.candidates.candidates}
    credits = await load_seed_credits(s, film_ids)
    tmdb = await load_tmdb_ids(s, film_ids)
    rows = [
        story_row(
            story_id=str(e.story.id),
            title=e.story.title,
            dek=story_dek(e.story),
            candidates=e.candidates,
            tmdb_by_film=tmdb,
            credits_by_film=credits,
        )
        for e in batch
    ]
    reply = await client.score(run_date, rows)
    kept: list[StoryCandidates] = []
    rejected: list[Story] = []
    for e in batch:
        answer = reply.stories[str(e.story.id)]
        e.story.news_score = answer.news_score
        if answer.rejected:
            rejected.append(e.story)
            continue
        by_id = {c.film.film_id: c for c in e.candidates.candidates}
        top = [by_id[f] for f in (UUID(f) for f in answer.film_ids) if f in by_id]
        if not top:
            raise MLServiceError(f"the ranker kept none of story {e.story.id}'s candidates")
        kept.append(
            StoryCandidates(
                story=e.story, candidates=CandidateSet(scored=tuple(top), limit=len(top))
            )
        )
    return kept, rejected


def _rule_verdicts(batch: Sequence[StoryCandidates]) -> list[tuple[Story, RuleVerdict]]:
    """The rule's verdict on each story (rule-verdicts spec §4.9), without writing anything.

    A failure inside the rule is logged and leaves that story alone without a verdict, so it
    goes to the model like an undecided one. It never fails the story or the batch, because the
    rule must not cost a model verdict."""
    verdicts: list[tuple[Story, RuleVerdict]] = []
    for entry in batch:
        try:
            verdict = decide(entry.story.title, story_dek(entry.story), entry.candidates)
            # Rendered here, so a verdict that cannot be stored is dropped with the rest.
            as_record(verdict)
        except Exception:
            log.exception("rule verdict failed for story %s", entry.story.id)
            continue
        verdicts.append((entry.story, verdict))
    return verdicts


def _audit_sample(rejected: set[UUID], rate: float) -> set[UUID]:
    """The rule rejections sent to the model as the audit sample: each with probability
    `rate`, so 1.0 sends every one and 0 none (rule-verdicts spec §4.9)."""
    return {story_id for story_id in rejected if random.random() < rate}


def _audit_answer(story: Story) -> tuple[UUID | None, bool]:
    """What the model answered for an audited story, as `RuleVerdictTally.add_audit` reads it:
    the film it linked, and whether it answered at all."""
    audit = (story.link_rule or {}).get("audit") or {}
    film_id = audit.get("film_id")
    return UUID(film_id) if film_id else None, audit.get("outcome") is not None


def _store_shadow_verdicts(
    verdicts: list[tuple[Story, RuleVerdict]],
) -> list[tuple[Story, RuleVerdict]]:
    """Store what the rule decided on each story the model is about to decide, without acting
    on it. `link_decided_by` stays `model`.

    In `shadow` that is every verdict. In `on` it is the undecided stories and the rule links:
    the rule rejections have already been written as rule verdicts. A rule link is stored for
    information only: ADR-0033 closed the link side, so it never skips the model.

    Returns the verdicts, for the health tally once the model's batch commits."""
    for story, verdict in verdicts:
        story.link_rule = as_record(verdict)
    return verdicts


async def _record_rule_verdict_health(
    session_factory: SessionFactory, *, run_id: UUID, tally: RuleVerdictTally
) -> None:
    """Write the run's rule-verdict health row (rule-verdicts spec §4.9). Logs and returns on
    failure; never raises.

    A telemetry row is not worth failing a run whose stories are already decided, as with
    retrieval health. Written even when the rule saw nothing, so that a *missing* row keeps its
    own meaning: the mode was `off`, or the link stage never ran."""
    try:
        async with _owned_session(session_factory) as s:
            s.add(
                RunRuleVerdictHealth(
                    run_id=run_id,
                    stories_seen=tally.stories_seen,
                    rule_links=tally.rule_links,
                    rule_rejections=tally.rule_rejections,
                    undecided=tally.undecided,
                    reject_agree=tally.reject_agree,
                    reject_disagree=tally.reject_disagree,
                    link_agree=tally.link_agree,
                    link_disagree=tally.link_disagree,
                    audited=tally.audited,
                    audit_agree=tally.audit_agree,
                )
            )
            await s.commit()
        log.info(
            "rule verdict health: seen=%d links=%d rejections=%d undecided=%d "
            "reject_agree=%d reject_disagree=%d link_agree=%d link_disagree=%d "
            "audited=%d audit_agree=%d",
            tally.stories_seen,
            tally.rule_links,
            tally.rule_rejections,
            tally.undecided,
            tally.reject_agree,
            tally.reject_disagree,
            tally.link_agree,
            tally.link_disagree,
            tally.audited,
            tally.audit_agree,
        )
    except Exception:
        log.exception("recording rule verdict health failed")


async def _read_audit_breach(
    session_factory: SessionFactory,
    *,
    run_id: UUID,
    tally: RuleVerdictTally,
    soft: float,
    hard: float,
    min_audited: int,
) -> AuditBreach | None:
    """Judge audit agreement over the trailing window (rule-verdicts spec §4.9): the earlier
    health rows inside `AUDIT_WINDOW`, plus this run's own counts read off the tally rather than
    its row, since that write is best-effort and a swallowed write must not disarm the guard.

    A failed read is logged and judged as no breach. The stories are decided by now, and a
    telemetry read is not worth stopping the daily chain over."""
    try:
        async with _owned_session(session_factory) as s:
            prior_audited, prior_agree = (
                await s.execute(
                    select(
                        func.coalesce(func.sum(RunRuleVerdictHealth.audited), 0),
                        func.coalesce(func.sum(RunRuleVerdictHealth.audit_agree), 0),
                    ).where(
                        RunRuleVerdictHealth.created_at >= datetime.now(UTC) - AUDIT_WINDOW,
                        RunRuleVerdictHealth.run_id != run_id,
                    )
                )
            ).one()
    except Exception:
        log.exception("reading the rule audit window failed")
        return None
    return audit_breach(
        int(prior_audited) + tally.audited,
        int(prior_agree) + tally.audit_agree,
        soft=soft,
        hard=hard,
        min_audited=min_audited,
    )


def _over_window(message: str | None, runs: int) -> str | None:
    """`message`, saying how many link runs it was judged over when that was more than this one
    (NEU-3057), so a breach on an hourly run is not read as that hour's alone."""
    if message is None or runs == 1:
        return message
    return f"{message} (over the last {runs} link runs)"


def _retrieve(index: CandidateIndex, story: Story, *, threshold: float, limit: int) -> CandidateSet:
    """One story's candidate set, scored on the headline + dek the classifier is shown."""
    return select_candidates(
        index,
        headline=story.title,
        dek=story_dek(story),
        threshold=threshold,
        limit=limit,
    )


async def _cluster_stage_sequential(
    *,
    session_factory: SessionFactory,
    gateway: StageGateway,
    run_id: UUID,
    model: str,
    film_ids: Sequence[UUID],
    attach_limit: int,
    cluster_max_tokens: int,
    dedup_days: int = 14,
    release_change_window_days: int = 14,
    story_confirm_days: int = 14,
    run_date: date,
) -> tuple[int, int, int, Usage, StageCounts]:
    # `cluster`, not `link` — the same run_link_ingest call that resolved the link stage above
    # resolves a second, independently configured provider here. That is the whole reason one
    # `AnthropicClient` threaded down from `run_link_stage` had to go (spec §5.3).
    client = gateway.for_stage("cluster")
    provider = gateway.provider_for("cluster")
    events_created = stories_clustered = stories_rejected = 0
    films_ok = films_failed = 0
    total_usage = Usage()
    for film_id in film_ids:
        calls = CallLog()  # see `_link_stage_retrieval` — owned outside the try on purpose
        try:
            async with _owned_session(session_factory) as s:
                cluster = await cluster_film_events(
                    s,
                    client=client,
                    model=model,
                    film_id=film_id,
                    attach_limit=attach_limit,
                    max_tokens=cluster_max_tokens,
                    dedup_days=dedup_days,
                    release_change_window_days=release_change_window_days,
                    story_confirm_days=story_confirm_days,
                    run_date=run_date,
                    calls=calls,
                )
                # One film, counted the same way the catch-block counts a failure, so a clean
                # cluster stage no longer persists as 0 processed / 0 failed — which on the
                # run row was indistinguishable from a stage that never ran (NEU-987). These
                # counters remain a whole-run total across both stages, so they still cannot
                # reproduce the per-stage decision; the guard reads the in-memory counts.
                await record_progress(s, run_id, processed_delta=1)
                await s.commit()
            events_created += cluster.events_created
            stories_clustered += cluster.stories_clustered
            stories_rejected += cluster.stories_rejected
            films_ok += 1
        except Exception:
            log.exception("clustering failed for film %s", film_id)
            async with _owned_session(session_factory) as s:
                await record_progress(s, run_id, failed_delta=1)
                await s.commit()
            films_failed += 1
        finally:
            total_usage += calls.usage
            if calls.results:
                async with _owned_session(session_factory) as s:
                    await record_llm_calls(
                        s,
                        run_id,
                        stage="cluster",
                        provider=provider,
                        model=model,
                        results=calls.results,
                    )
                    await s.commit()
    return (
        events_created,
        stories_clustered,
        stories_rejected,
        total_usage,
        # Counted in films, not events: a film can cluster fine and yield no new event. What a
        # lone failure means here is settled once by STAGE_KINDS["cluster"] (NEU-987/NEU-988):
        # an unclustered film is re-selected every run until it clusters.
        StageCounts(processed=films_ok, failed=films_failed),
    )


async def run_link_ingest(
    *,
    session_factory: SessionFactory,
    gateway: StageGateway,
    run_id: UUID,
    model: str,
    cluster_model: str,
    recency_days: int,
    attach_limit: int = 25,
    batch_size: int,
    floor: float,
    cluster_max_tokens: int = 8192,  # see `link_cluster_max_tokens` (config.py) for why 8192
    dedup_days: int = 14,
    release_change_window_days: int = 14,
    story_confirm_days: int = 14,
    retrieval_threshold: float = DEFAULT_SCORE_THRESHOLD,
    retrieval_max_candidates: int = DEFAULT_CANDIDATE_LIMIT,
    retrieval_max_zero_candidate_rate: float = MAX_ZERO_CANDIDATE_RATE,
    retrieval_min_mean_candidates: float = MIN_MEAN_CANDIDATES,
    retrieval_health_min_stories: int = MIN_STORIES_FOR_BREACH,
    retrieval_saturation_warn_rate: float = SATURATION_WARN_RATE,
    tmdb_client: TMDBClient | None = None,
    resolve_thresholds: Thresholds | None = None,
    resolve_mentions_per_run: int = DEFAULT_MENTIONS_PER_RUN,
    resolve_model: str = DEFAULT_RESOLVE_MODEL,
    rule_reject_mode: RuleMode = "off",
    rule_audit_rate: float = AUDIT_RATE,
    rule_audit_soft: float = AUDIT_SOFT,
    rule_audit_hard: float = AUDIT_HARD,
    rule_audit_min: int = AUDIT_MIN_AUDITED,
    arrangement: LinkArrangement = "today",
    ml_client: MLServiceClient | None = None,
    classifier_warn_low: float = classifier_health.WARN_LOW,
    classifier_warn_high: float = classifier_health.WARN_HIGH,
    classifier_reject_max: float = classifier_health.REJECT_MAX,
    classifier_health_min_stories: int = classifier_health.MIN_STORIES,
    recheck: bool = False,
) -> LinkIngestResult:
    identity = arrangement == IDENTITY_CLUSTER_NEWS
    if identity and ml_client is None:
        raise ValueError("LINK_ARRANGEMENT=identity>cluster-news needs the inference service")
    run_date = datetime.now(UTC).date()
    cutoff = datetime.now(UTC) - timedelta(days=recency_days)

    # The link path owns the catalog read it needs. **No roster is built at all** — deleting
    # that ~50k-token prefix was the project's whole point (spec §1) — and a failed index
    # build is deliberately *not* caught: with no roster left to fall back to (NEU-1004,
    # spec §5.5), an unbuildable index would zero-candidate the whole backlog and reject it,
    # so the run must crash and finalize `failed` instead.
    async with _owned_session(session_factory) as s:
        index = await build_candidate_index(s)

    # The daily run's recheck (NEU-3057, ADR-0036): before the pending stories are selected,
    # so the stories it reopens are judged with them. On the index just built, so a film the
    # recheck finds is one the link call can be offered.
    reopened = None
    if recheck:
        reopened = await reopen_rechecked(
            session_factory,
            index=index,
            cutoff=cutoff,
            threshold=retrieval_threshold,
            limit=retrieval_max_candidates,
        )

    async with _owned_session(session_factory) as s:
        result = await s.execute(
            select(Story.id).where(
                Story.link_status == "pending",
                func.coalesce(Story.published_at, Story.fetched_at) >= cutoff,
            )
        )
        pending_ids = [row[0] for row in result.all()]
    tally = RetrievalTally()
    rule_tally = RuleVerdictTally()
    classifier_tally = ClassifierTally()
    # Which models judge this run's stories, as the service reports them now. A failed read
    # is logged and leaves them unknown: the batches fail on their own if the service is down.
    checksums: dict[str, str | None] = {}
    if identity and ml_client is not None:
        try:
            checksums = classifier_health.model_checksums(await ml_client.health())
        except MLServiceError:
            log.exception("reading the inference service's /health failed")
    linked, rejected, link_usage, link_counts = await _link_stage_retrieval(
        session_factory=session_factory,
        gateway=gateway,
        run_id=run_id,
        model=model,
        index=index,
        pending_ids=pending_ids,
        batch_size=batch_size,
        floor=floor,
        run_date=run_date,
        threshold=retrieval_threshold,
        limit=retrieval_max_candidates,
        tally=tally,
        rule_reject_mode=rule_reject_mode,
        rule_tally=rule_tally,
        rule_audit_rate=rule_audit_rate,
        ml_client=ml_client if identity else None,
        classifier_tally=classifier_tally,
    )
    # Both tiers are read off the tally rather than off the row: that write is best-effort by
    # contract, and an outage that swallowed it must not also disarm the guards. A run under the
    # minimum is judged with the link runs before it (NEU-3057): their rows, and this tally.
    retrieval_window = await trailing_tally(
        session_factory, run_id=run_id, tally=tally, min_stories=retrieval_health_min_stories
    )
    saturation_note = _over_window(
        soft_breach_note(
            retrieval_window.tally,
            warn_rate=retrieval_saturation_warn_rate,
            min_stories=retrieval_health_min_stories,
        ),
        retrieval_window.runs,
    )
    # Immediately after the stage that produced the numbers: a *missing* health row is how
    # "retrieval did not run at all" is told apart from a run whose retrieval found nothing.
    # The soft-tier verdict is written with it, so the row and the detail line below cannot
    # disagree about the run they both describe.
    await record_retrieval_health(
        session_factory, run_id=run_id, tally=tally, soft_breach=saturation_note is not None
    )
    if rule_reject_mode != "off":
        await _record_rule_verdict_health(session_factory, run_id=run_id, tally=rule_tally)
    # Classifier health (NEU-3047, D-3047.12), only under the arrangement that has a
    # classifier: like the other two, both tiers are read off the tally, not the row.
    classifier_note = classifier_error = None
    if identity:
        classifier_window = await classifier_health.trailing_tally(
            session_factory,
            run_id=run_id,
            tally=classifier_tally,
            min_stories=classifier_health_min_stories,
        )
        classifier_note = _over_window(
            classifier_health.soft_breach_note(
                classifier_window.tally,
                low=classifier_warn_low,
                high=classifier_warn_high,
                min_stories=classifier_health_min_stories,
            ),
            classifier_window.runs,
        )
        await classifier_health.record_classifier_health(
            session_factory,
            run_id=run_id,
            tally=classifier_tally,
            soft_breach=classifier_note is not None,
            checksums=checksums,
        )
        classifier_error = _over_window(
            classifier_health.hard_breach_error(
                classifier_window.tally,
                maximum=classifier_reject_max,
                min_stories=classifier_health_min_stories,
            ),
            classifier_window.runs,
        )
        if classifier_error:
            log.error("%s", classifier_error)
        elif classifier_note:
            log.warning("%s", classifier_note)
    # Judged only while the reject side is `on`: that is when rule rejections are acted on,
    # and flipping the mode back to `shadow` is how a hard breach is answered.
    audit = None
    if rule_reject_mode == "on":
        audit = await _read_audit_breach(
            session_factory,
            run_id=run_id,
            tally=rule_tally,
            soft=rule_audit_soft,
            hard=rule_audit_hard,
            min_audited=rule_audit_min,
        )
    audit_error = audit.message if audit is not None and audit.level == "hard" else None
    if audit_error:
        log.error("%s", audit_error)
    elif audit is not None:
        log.warning("%s", audit.message)
    if saturation_note:
        log.warning("%s", saturation_note)
    retrieval_breach = _over_window(
        hard_breach_error(
            retrieval_window.tally,
            max_zero_candidate_rate=retrieval_max_zero_candidate_rate,
            min_mean_candidates=retrieval_min_mean_candidates,
            min_stories=retrieval_health_min_stories,
        ),
        retrieval_window.runs,
    )
    if retrieval_breach:
        log.error("%s", retrieval_breach)
    async with _owned_session(session_factory) as s:
        await record_llm_usage(
            s,
            run_id,
            stage="link",
            provider=gateway.provider_for("link"),
            model=model,
            usage=link_usage,
        )
        await s.commit()

    # --- Stage 2: cluster + classify, per film with unclustered linked stories ---
    async with _owned_session(session_factory) as s:
        clustered = exists().where(EventStory.story_id == Story.id)
        film_ids = [
            fid
            for fid in (
                await s.execute(
                    select(Story.film_id)
                    .where(
                        Story.link_status == "linked",
                        Story.film_id.is_not(None),
                        ~clustered,
                    )
                    .distinct()
                )
            )
            .scalars()
            .all()
            if fid is not None
        ]

    (
        events_created,
        stories_clustered,
        stories_rejected,
        cluster_usage,
        cluster_counts,
    ) = await _cluster_stage_sequential(
        session_factory=session_factory,
        gateway=gateway,
        run_id=run_id,
        model=cluster_model,
        film_ids=film_ids,
        attach_limit=attach_limit,
        cluster_max_tokens=cluster_max_tokens,
        dedup_days=dedup_days,
        release_change_window_days=release_change_window_days,
        story_confirm_days=story_confirm_days,
        run_date=run_date,
    )
    async with _owned_session(session_factory) as s:
        await record_llm_usage(
            s,
            run_id,
            stage="cluster",
            provider=gateway.provider_for("cluster"),
            model=cluster_model,
            usage=cluster_usage,
        )
        await s.commit()

    # --- Stage 3: resolve the person mentions clustering just extracted (D-21) ---
    # Inside the link run rather than beside it: the mentions are written by the stage above,
    # so the ordering is a data dependency and not a scheduling choice, and a `resolve` run
    # kind would put a second row on `/admin/runs` for one pass of one daily stage. Skipped
    # entirely without a TMDB client — every caller that resolves passes one, and the ones
    # that exercise the LLM stages alone are not made to open a client they never call.
    resolution = ResolutionResult()
    org_resolution = ResolutionResult()
    if tmdb_client is not None:
        resolution = await run_resolution(
            session_factory=session_factory,
            client=tmdb_client,
            run_id=run_id,
            thresholds=resolve_thresholds,
            limit=resolve_mentions_per_run,
            # The fourth stage this run may resolve a provider for (D-22), and the only one
            # it may never call: the band the closed-set tiebreak answers is empty on a run
            # whose names all separated on the arithmetic, and the pass resolves the stage
            # where the band is rather than here.
            gateway=gateway,
            resolve_model=resolve_model,
        )
        # --- Stage 3b: the same pass over the studios and franchises (EF-12) ---
        # A second backlog rather than a second stage: same run row, same `resolve` gateway
        # stage, same thresholds, one more clause on the detail line. After the person arm
        # rather than before it because the two are independent and the person arm is the one
        # with a production history — a TMDB outage that exhausts the budget should exhaust it
        # on the mentions that have been resolving since M4 shipped.
        org_resolution = await run_org_resolution(
            session_factory=session_factory,
            client=tmdb_client,
            run_id=run_id,
            thresholds=resolve_thresholds,
            limit=resolve_mentions_per_run,
            gateway=gateway,
            resolve_model=resolve_model,
            # What the person arm already wrote to this run's one `resolve` usage row, so
            # this arm writes the total rather than replacing it (`run_mention_pass`).
            carried_usage=resolution.usage,
        )

    # Independent guards, joined only here. `total_failure_error` watches model availability
    # on its narrow "produced nothing at all" rule; the retrieval breach watches the rate at
    # which retrieval disposes of stories no model ever sees (ADR-0010); the audit breach
    # watches whether the rule still agrees with the model on the stories it decides alone
    # (NEU-2957). A run can trip several, and the error names each one that fired.
    error = (
        "; ".join(
            filter(
                None,
                (
                    total_failure_error(link=link_counts, cluster=cluster_counts),
                    retrieval_breach,
                    audit_error,
                    classifier_error,
                ),
            )
        )
        or None
    )
    async with _owned_session(session_factory) as s:
        await finalize_run(
            s,
            run_id,
            status="failed" if error else "succeeded",
            error=error,
            # The soft tier's clause is appended, not interpolated: it is absent on a healthy
            # run, and a "saturation fine" present on every line is one the eye stops seeing.
            detail="; ".join(
                filter(
                    None,
                    (
                        f"linked {linked}, rejected {rejected}",
                        None if reopened is None else f"reopened {reopened} for the recheck",
                        f"{events_created} events from {stories_clustered} stories "
                        f"({stories_rejected} stale-stage rejected)",
                        resolution.detail(),
                        org_resolution.detail("organisations"),
                        saturation_note,
                        classifier_note,
                    ),
                )
            ),
        )
        await s.commit()
    return LinkIngestResult(linked, rejected)
