"""In-process ingestion orchestration for the scheduled jobs, all nine of which Prefect starts
on the worker (ADR-0031; cut over by NEU-2658 to NEU-2661, and `images` born on it, NEU-3106),
each on its row in `orchestration/flows/deployments.py`, the one place a schedule is written.

Each stage runner builds its own client + session, runs one pipeline to completion, and
always finalizes its run (→ `failed` on an unexpected crash) — the same contract the
`/admin/ingest/*` trigger endpoints rely on, so `routers.ingest_admin` imports these
rather than duplicating the wiring.

`run_sweep` is deliberately **not** one of `run_daily`'s stages (spec §6.1, ADR-0013): the
daily chain is fail-fast, so a TMDB hiccup partway through a ~45-minute sweep would abort
feeds, link *and* synthesize for the day. It runs as its own job, ahead of the daily one, so
films it admits are in the retrieval index for that day's link pass, and carries its own
deadman URL — a sweep that stops running would otherwise be invisible in the daily check's
ping. Prefect starts both on the worker (NEU-2660), each on its row in
`orchestration/flows/deployments.py`, and the daily job waits for the sweep, up to 45 minutes.

`run_daily` / `run_hourly` run the stages **sequentially in one process**: because each
stage is awaited to completion before the next begins, `synthesize` cannot start until
`link` has fully finished — there is no HTTP poll window to time out. Both chains are
fail-fast: the first stage that does not reach `succeeded` aborts the rest.

Both run `link` and `synthesize` since NEU-3057 (ADR-0037): the hourly job is feeds → link →
synthesize, so a story is published within the hour it is fetched, and the daily job keeps its
link run for the recheck, which reopens the rejections whose candidates have since gained a
film. The two stages run under one advisory lock (`ingest/link_lock.py`): the daily job waits
for it, and an hourly job that finds it taken skips them and succeeds. A best-effort
Uptime Kuma push ping drives alerting (NEU-1582): `?status=up` with the duration on success,
`?status=down` with the failing stage's error on failure, and no start ping — a run that never
reports is caught by the push monitor's interval expiring.

`run_providers` is a fourth job on the same terms as the sweep: the D-27 watch-provider poll
reads a working set the sweep has already dropped (films past their theatrical release), makes
no model calls, and carries its own deadman so a poll that stops running does not hide behind a
green sweep. It runs **two** phases over that one working set — providers (D-27/D-28) and then
videos (D-35) — because the video poll wants the same selection query on the same cadence, and
a second run kind for it would open a second row saying the same thing about the same films.
Neither it nor the hourly job waits for another job, and none waits for either; the hourly
job's link and synthesize runs and the daily one's only take turns.

`run_notify` is the fifth job: M7's decision pass (D-31), scheduled after the daily chain
rather than inside it. It reads the events that chain published and writes `app.notification`;
running it as a fifth stage would tie it to the chain's fail-fast rule, so a link-stage outage
would mean nobody hears about the release dates the tmdb stage did card. It only decides: it
writes `queued` digest rows and sends nothing, because the digest is the only delivery
(ADR-0021) and the digest jobs do the sending. It carries its own deadman. Its row runs after
the daily job's, and waits for it up to 45 minutes (NEU-2661).

`run_digest` is the sixth and seventh: M7's digest sender (D-33), one job per cadence.
It reads the `queued` digest rows the notify pass wrote for every user on that cadence and
mails one digest each — weekly, with the "your slate" section after the timeline. Two jobs rather
than one arm with a day-of-week check because a schedule is the cadence, and a push monitor
has one interval: each cadence pings its own deadman. Both rows run after notify's and wait for
it; the weekly one's cron weekday is held to `SLATE_WEEKDAY`'s default by the app's suite.

`run_purge` is the eighth (AM-22, ADR-0030): it removes every account whose pending deletion
has run out, every account that never verified its address within `UNVERIFIED_PURGE_DAYS` (FT-22,
NEU-3474), every expired session, and the waitlist within 30 days of its launch notice (WL-15,
NEU-3407), then checks the subscription mirror against Stripe and fails if that changed anyone's
access (SB-18, NEU-3413), then mails the subscribers whose renewal is near and fails if an annual
one was mailed late (SB-20, NEU-3420). Its own job and deadman rather than an arm of `notify`, so
a failed purge neither fails a mail-decision task nor hides behind one. It makes no model call. It
was the first job Prefect started (NEU-2658), and it waits for no other.

`run_images` is the ninth (NEU-3106, ADR-0036): it stores every image the catalog names in the
image host's bucket, at every size, so a TMDB outage blanks only what was added since its last
run. Its own job and deadman: it is not a stage in any chain, and a job that stopped running
would leave every other check green. It makes no model call and sends no mail, refuses to
start without the bucket's credentials, and stops cleanly at its time budget; the next run
carries on from the bucket's listing. It runs after the daily chain's digests, and waits for no
other job.

Every mode reports a crash — and only a crash — to the error tracker: a stage that
`_finalize_failed`s, or an exception that escapes `main`, is one event tagged `pipeline_mode`.
Per-item failures the pipelines log and carry on past are breadcrumbs, not events (ADR-0025).
`raise-test-error` raises `PipelineTestError` so the runbook can prove that path end to end.

Every mode but `raise-test-error` first refuses to run on an image that disagrees with the
schema (NEU-2656, `upmovies.schema_revision`): it logs both revisions, pings its own deadman down
and exits 1, before any configuration guard and without opening a run row.

Entry point: `python -m upmovies.pipeline_run {daily|hourly|sweep|providers|notify|digest
{daily|weekly}|purge|images|raise-test-error}`.
"""

import asyncio
import logging
import sys
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import AsyncExitStack, asynccontextmanager, contextmanager
from datetime import UTC, date, datetime, timedelta
from typing import Literal, NamedTuple
from uuid import UUID

import httpx
import sentry_sdk
from opentelemetry import trace
from pydantic import SecretStr
from sqlalchemy import select

from upmovies.app.services.digest_sender import (
    DIGEST_RUN_KIND,
    SEND_CADENCES,
    DigestCadence,
    digest_detail,
    send_digests,
)
from upmovies.app.services.notify_service import notify_detail, run_notify_pass
from upmovies.app.services.purge_service import PURGE_RUN_KIND, purge_detail, run_purge_pass
from upmovies.billing.gateway import open_stripe, validate_billing_configuration
from upmovies.billing.reconcile import reconcile_detail, run_reconcile_pass
from upmovies.billing.renewal_notice import renewal_notice_detail, run_renewal_notice_pass
from upmovies.config import Settings, get_settings, secret_value
from upmovies.db import SessionLocal
from upmovies.ingest.images import (
    IMAGES_RUN_KIND,
    http_client,
    images_detail,
    images_failure,
    r2_store,
    run_images_pass,
    validate_images_configuration,
)
from upmovies.ingest.link_lock import link_lock
from upmovies.ingest.models import IngestRun
from upmovies.ingest.providers import providers_detail, run_provider_poll
from upmovies.ingest.release_dates import release_dates_detail, run_release_date_poll
from upmovies.ingest.runs import create_run, finalize_run, mark_stale_runs_cancelled
from upmovies.ingest.sweep import (
    AdmissionTranches,
    CollectionEventResult,
    CompanyEventResult,
    ConfirmEventResult,
    CreditDetachmentResult,
    CreditEventResult,
    EnumerateResult,
    FieldEventResult,
    RefreshResult,
    ReleaseEventResult,
    run_collection_events,
    run_company_events,
    run_confirmation_events,
    run_credit_attachment_events,
    run_credit_detachment_events,
    run_field_change_events,
    run_release_date_events,
    run_sweep_enumerate,
    run_sweep_refresh,
    sweep_detail,
    validate_sweep_configuration,
)
from upmovies.ingest.tmdb.client import TMDBClient
from upmovies.ingest.tmdb.export import MovieExportSource
from upmovies.ingest.tmdb.service import run_tmdb_ingest
from upmovies.ingest.videos import run_video_poll, videos_detail
from upmovies.link.arrangement import IDENTITY_CLUSTER_NEWS, validate_arrangement_configuration
from upmovies.link.ml_client import MLServiceClient
from upmovies.link.pipeline import run_link_ingest
from upmovies.link.resolve.scoring import Thresholds
from upmovies.llm import Gateway, validate_stage_configuration
from upmovies.logging_config import configure_logging
from upmovies.mail import MailGateway, validate_mail_configuration
from upmovies.news.fetcher import run_feeds_ingest
from upmovies.schema_revision import find_mismatch
from upmovies.synthesize.pipeline import run_synthesize_ingest
from upmovies.telemetry import init_sentry, pipeline_integrations, record_handled_exception

log = logging.getLogger(__name__)
_tracer = trace.get_tracer(__name__)

# A stage runner: given (run_id, settings), run one pipeline to completion and finalize it.
StageRunner = Callable[[UUID, Settings], Awaitable[None]]


def _session_factory():
    return SessionLocal()


async def _finalize_failed(run_id: UUID, exc: Exception) -> None:
    # A crashed stage is a *handled* error — caught so the run row is finalized — and so never
    # reaches the instrumentation's own hooks; recorded here so its trace does not read as a
    # success (the instrumentation contract, NEU-1590).
    record_handled_exception(exc)
    # For the same reason it reaches no Sentry hook either, so it is reported here: one event per
    # crashed run, tagged with the mode `_reports_crashes` set (ADR-0025).
    sentry_sdk.capture_exception(exc)
    async with SessionLocal() as s:
        await finalize_run(s, run_id, status="failed", error=str(exc))
        await s.commit()


async def run_tmdb_stage(run_id: UUID, settings: Settings) -> None:
    try:
        today = date.today()
        async with TMDBClient.from_settings(settings) as client:
            await run_tmdb_ingest(
                session_factory=_session_factory,
                client=client,
                run_id=run_id,
                release_date_gte=today - timedelta(days=settings.tmdb_release_window_past_days),
                release_date_lte=today + timedelta(days=settings.tmdb_release_window_future_days),
                min_popularity=settings.tmdb_min_popularity,
                failure_threshold=settings.ingest_consecutive_failure_threshold,
                excluded_statuses=settings.tmdb_excluded_statuses,
                min_runtime=settings.tmdb_min_runtime,
            )
    except Exception as e:
        log.exception("tmdb ingest crashed")
        await _finalize_failed(run_id, e)


async def run_feeds_stage(run_id: UUID, settings: Settings) -> None:
    try:
        await run_feeds_ingest(
            session_factory=_session_factory,
            run_id=run_id,
            recency_days=settings.feed_recency_days,
        )
    except Exception as e:
        log.exception("feeds ingest crashed")
        await _finalize_failed(run_id, e)


@asynccontextmanager
async def _resolve_client(settings: Settings) -> AsyncIterator[TMDBClient | None]:
    """The TMDB client person resolution reads `/search/person` through, or None when
    `RESOLVE_ENABLED` is off.

    A context manager yielding None rather than a flag threaded into `run_link_ingest`: with
    the switch off no client should be *opened* either, and the one place that can honour
    that is the one place that would open it."""
    if not settings.resolve_enabled:
        yield None
        return
    async with TMDBClient.from_settings(settings) as client:
        yield client


@asynccontextmanager
async def _ml_client(settings: Settings) -> AsyncIterator[MLServiceClient | None]:
    """The inference service's client under `LINK_ARRANGEMENT=identity>cluster-news`, or None
    under `today`, which asks the service nothing (NEU-3047). Opened per run, like the TMDB
    client above it."""
    if settings.link_arrangement != IDENTITY_CLUSTER_NEWS or not settings.ml_service_url:
        yield None
        return
    async with MLServiceClient(settings.ml_service_url) as client:
        yield client


async def run_link_stage(run_id: UUID, settings: Settings, *, recheck: bool = False) -> None:
    """The link stage. `recheck` is the daily job's (NEU-3057): reopen the rejections whose
    candidates have gained a film before selecting the pending stories."""
    try:
        # One gateway, three stages: `link`, `cluster` and `resolve` all run inside
        # `run_link_ingest` and each resolves its own provider from it. This used to be one
        # `AnthropicClient` opened here and threaded down to every stage (NEU-980, spec §5.3).
        #
        # The TMDB client is the fourth pass's and not the `resolve` stage's: person resolution
        # (D-21) is deterministic Python over `/search/person`, and it runs here rather than
        # as a scheduled job of its own because it reads what clustering wrote a moment earlier. The
        # model it does reach for — the closed-set tiebreak (D-22) — answers only the narrow
        # band that arithmetic could not separate, which is why it is a stage on the gateway
        # above rather than a second client opened beside the TMDB one.
        # `RESOLVE_ENABLED=false` hands `run_link_ingest` no client at all, which is what
        # makes the switch a genuine skip rather than a pass that runs and discards its work.
        async with (
            Gateway(settings) as gateway,
            _resolve_client(settings) as tmdb_client,
            _ml_client(settings) as ml_client,
        ):
            await run_link_ingest(
                session_factory=_session_factory,
                gateway=gateway,
                run_id=run_id,
                model=settings.link_model,
                cluster_model=settings.cluster_model,
                recency_days=settings.link_recency_days,
                attach_limit=settings.link_cluster_attach_limit,
                batch_size=settings.link_batch_size,
                floor=settings.link_confidence_floor,
                cluster_max_tokens=settings.link_cluster_max_tokens,
                dedup_days=settings.link_singular_dedup_days,
                release_change_window_days=settings.link_release_change_window_days,
                story_confirm_days=settings.sweep_story_confirm_days,
                retrieval_threshold=settings.link_retrieval_threshold,
                retrieval_max_candidates=settings.link_retrieval_max_candidates,
                retrieval_max_zero_candidate_rate=settings.link_retrieval_max_zero_candidate_rate,
                retrieval_min_mean_candidates=settings.link_retrieval_min_mean_candidates,
                retrieval_health_min_stories=settings.link_retrieval_health_min_stories,
                retrieval_saturation_warn_rate=settings.link_retrieval_saturation_warn_rate,
                rule_reject_mode=settings.link_rule_reject_mode,
                rule_audit_rate=settings.link_rule_audit_rate,
                rule_audit_soft=settings.link_rule_audit_soft,
                rule_audit_hard=settings.link_rule_audit_hard,
                rule_audit_min=settings.link_rule_audit_min,
                tmdb_client=tmdb_client,
                resolve_thresholds=Thresholds(
                    accept_floor=settings.resolve_accept_floor,
                    accept_margin=settings.resolve_accept_margin,
                ),
                resolve_mentions_per_run=settings.resolve_mentions_per_run,
                resolve_model=settings.resolve_model,
                arrangement=settings.link_arrangement,
                ml_client=ml_client,
                classifier_warn_low=settings.link_classifier_reject_warn_low,
                classifier_warn_high=settings.link_classifier_reject_warn_high,
                classifier_reject_max=settings.link_classifier_reject_max,
                classifier_health_min_stories=settings.link_classifier_health_min_stories,
                recheck=recheck,
            )
    except Exception as e:
        log.exception("link ingest crashed")
        await _finalize_failed(run_id, e)


async def run_synthesize_stage(run_id: UUID, settings: Settings) -> None:
    try:
        async with Gateway(settings) as gateway:
            await run_synthesize_ingest(
                session_factory=_session_factory,
                gateway=gateway,
                run_id=run_id,
                model=settings.summary_model,
                prompt_version=settings.summary_prompt_version,
            )
    except Exception as e:
        log.exception("synthesize ingest crashed")
        await _finalize_failed(run_id, e)


async def run_sweep_stage(run_id: UUID, settings: Settings) -> None:
    """Every sweep phase against one run row: enumerate, refresh, card the field changes and
    the credit attachments refreshing produced, then the run's terminal status.

    The odd one out among the stage runners: the phases it calls do **not** finalize. They
    share a single `ingest_run` row — one sweep, one row on `/admin/runs` — so the status,
    the error, and the detail line carrying every phase's counters are written here (§6.2).
    """
    try:
        today = date.today()
        now = datetime.now(UTC)
        async with TMDBClient.from_settings(settings) as client:
            enumerated = await run_sweep_enumerate(
                session_factory=_session_factory,
                client=client,
                run_id=run_id,
                today=today,
                excluded_statuses=settings.tmdb_excluded_statuses,
                dormancy_days=settings.sweep_dormancy_days,
                corroboration_threshold=settings.sweep_corroboration_threshold,
                tranches=AdmissionTranches.from_settings(settings),
                reuse_hours=settings.sweep_enumerate_reuse_hours,
                rewalk_days=settings.sweep_enumerate_rewalk_days,
                export_source=MovieExportSource() if settings.sweep_export_diff_enabled else None,
                failure_threshold=settings.ingest_consecutive_failure_threshold,
            )
            # Unconditional, even when enumerate gave up. Refresh is the phase the whole
            # catalog-sourced-event feature rests on (§6.2), and skipping it on an enumerate
            # abort would mean a TMDB flake in the last few of ~7,500 people silently costs
            # the catalog a day of movement. Its own consecutive-failure guard bounds what a
            # real outage costs to find out: `INGEST_CONSECUTIVE_FAILURE_THRESHOLD` requests.
            refreshed = await run_sweep_refresh(
                session_factory=_session_factory,
                client=client,
                run_id=run_id,
                today=today,
                excluded_statuses=settings.tmdb_excluded_statuses,
                dormancy_days=settings.sweep_dormancy_days,
                dormant_refresh_days=settings.sweep_dormant_refresh_days,
                failure_threshold=settings.ingest_consecutive_failure_threshold,
            )
        # Outside the TMDB client: this phase reads the changes the two above wrote and makes
        # no HTTP calls. Unconditional for the same reason refresh is — a refresh whose
        # changes are never read produces exactly as much as no refresh at all — and it runs
        # last so this pass's own upserts are already in `film_field_change` (ADR-0014).
        # Production starts wait out the attachment quarantine (NEU-3077).
        carded = await run_field_change_events(
            session_factory=_session_factory,
            run_id=run_id,
            now=now,
            lookback_days=settings.sweep_event_lookback_days,
            quarantine_hours=settings.sweep_credit_quarantine_hours,
            failure_threshold=settings.ingest_consecutive_failure_threshold,
        )
        # The credit half, on the same terms and the same window as the field half — and
        # separately, because the two read different tables and a failure in one says nothing
        # about the other. Last, for the same reason: `_rebuild_joins` writes
        # `film_credit_change` during refresh, so this pass's own attachments are in hand.
        #
        # The one carding phase that takes a TMDB client, and so the one inside a client of
        # its own: the sanity holds (D-8) read `/person/{id}` for birth and death dates. It is
        # a second `async with` rather than an extension of the one above because the phase
        # order is load-bearing — this must run after `run_field_change_events`, which reads
        # the changes refresh wrote — and tmdb-proxy holds the one TMDB budget whichever client
        # asks (ops ADR-0012). Lazily, once per person, and only for people
        # about to be carded, so most passes make no request here at all.
        async with TMDBClient.from_settings(settings) as client:
            attached = await run_credit_attachment_events(
                session_factory=_session_factory,
                run_id=run_id,
                now=now,
                lookback_days=settings.sweep_event_lookback_days,
                quarantine_hours=settings.sweep_credit_quarantine_hours,
                story_confirm_days=settings.sweep_story_confirm_days,
                client=client,
                max_films_per_day=settings.sweep_sanity_max_films_per_day,
                posthumous_years=settings.sweep_sanity_posthumous_years,
                min_age_years=settings.sweep_sanity_min_age_years,
                failure_threshold=settings.ingest_consecutive_failure_threshold,
            )
        # The detachment half (NEU-1200), on the same terms and the same window as the
        # attachment half — and separately, because the two read the same table with
        # different filters and a failure in one says nothing about the other.
        detached = await run_credit_detachment_events(
            session_factory=_session_factory,
            run_id=run_id,
            now=now,
            lookback_days=settings.sweep_event_lookback_days,
            dwell_days=settings.sweep_credit_dwell_days,
            failure_threshold=settings.ingest_consecutive_failure_threshold,
        )
        # The release-date half (NEU-1121), reading `film_release_date_change` — which the
        # refresh above has just written, same as the credit half. Its own phase because its
        # source table is its own: the field half reads the `catalog.film` trigger and no
        # longer touches release dates at all.
        released = await run_release_date_events(
            session_factory=_session_factory,
            run_id=run_id,
            now=now,
            lookback_days=settings.sweep_event_lookback_days,
            corroboration_window_days=settings.link_release_change_window_days,
            failure_threshold=settings.ingest_consecutive_failure_threshold,
        )
        # The studio half (EF-5), reading `film_company_change` — which the refresh above has
        # just written, same as the credit and release-date halves. Its own phase because its
        # source table is its own, and last because it is the newest and the cheapest to lose:
        # one failure here must cost nothing that ran before it. No TMDB client, unlike the
        # credit attachment phase — a company has no birthday to check.
        companies = await run_company_events(
            session_factory=_session_factory,
            run_id=run_id,
            now=now,
            lookback_days=settings.sweep_event_lookback_days,
            quarantine_hours=settings.sweep_credit_quarantine_hours,
            max_films_per_day=settings.sweep_company_sanity_max_films_per_day,
            story_confirm_days=settings.sweep_story_confirm_days,
            failure_threshold=settings.ingest_consecutive_failure_threshold,
        )
        # The franchise half (EF-5, NEU-1434), reading the `collection_id` rows of
        # `film_field_change` — the same table the status phase above reads, and written by
        # the same refresh. Its own phase for the reasons `sweep.collection_events` documents,
        # and last on the studio half's reasoning: newest, and the cheapest to lose.
        collections = await run_collection_events(
            session_factory=_session_factory,
            run_id=run_id,
            now=now,
            lookback_days=settings.sweep_event_lookback_days,
            quarantine_hours=settings.sweep_credit_quarantine_hours,
            story_confirm_days=settings.sweep_story_confirm_days,
            failure_threshold=settings.ingest_consecutive_failure_threshold,
        )
        # Last of all, and after every carder, because it reads what they stamped (D-1446.4).
        # A story card the catalog has now caught up with stops being a rumor here — which is
        # a state change the timeline and the digest's Unconfirmed pill reflect.
        confirmed = await run_confirmation_events(
            session_factory=_session_factory,
            run_id=run_id,
            now=now,
            quarantine_hours=settings.sweep_credit_quarantine_hours,
            failure_threshold=settings.ingest_consecutive_failure_threshold,
        )
        # Inside the `try` deliberately: a stage runner that lets an exception escape leaves
        # the run `running` and skips the deadman's down ping, so the write that finalizes has
        # to be covered by the same net as the work it reports on.
        await _finalize_sweep(
            run_id,
            enumerated,
            refreshed,
            carded,
            attached,
            detached,
            released,
            companies,
            collections,
            confirmed,
        )
    except Exception as e:
        log.exception("sweep crashed")
        await _finalize_failed(run_id, e)


async def _finalize_sweep(
    run_id: UUID,
    enumerated: EnumerateResult,
    refreshed: RefreshResult,
    carded: FieldEventResult,
    attached: CreditEventResult,
    detached: CreditDetachmentResult,
    released: ReleaseEventResult,
    companies: CompanyEventResult,
    collections: CollectionEventResult,
    confirmed: ConfirmEventResult,
) -> None:
    """Write the sweep's terminal status: `failed` iff a phase gave up on consecutive
    failures, and the every-phase detail line either way — a run that aborted still reports
    what it managed to do before it did."""
    aborts = [
        f"{phase} phase {result.abort_error}"
        for phase, result in (
            ("enumerate", enumerated),
            ("refresh", refreshed),
            ("events", carded),
            ("credits", attached),
            ("credit removals", detached),
            ("release dates", released),
            ("companies", companies),
            ("collections", collections),
            ("confirmation", confirmed),
        )
        if result.aborted
    ]
    async with SessionLocal() as s:
        await finalize_run(
            s,
            run_id,
            status="failed" if aborts else "succeeded",
            error="; ".join(aborts) or None,
            detail=sweep_detail(
                enumerated,
                refreshed,
                carded,
                attached,
                detached,
                released,
                companies,
                collections,
                confirmed,
            ),
        )
        await s.commit()


async def run_providers_stage(run_id: UUID, settings: Settings) -> None:
    """The daily catalog poll against one run row: the watch-provider pass (D-27) over the
    whole scoped set, then the release-date pass (D-26) over its released half and the video
    pass (D-35) over its unreleased half, then the run's terminal status.

    Three phases, sequenced here the way the sweep's are, and *not* folded into one loop over
    the films: each carries its own abort guard, so a TMDB outage on one endpoint costs that
    endpoint's pass and leaves the others' work committed. Sequential rather than concurrent
    because they share one TMDB budget at tmdb-proxy (ops ADR-0012) — overlapping them would
    buy no throughput and would interleave two films' writes under one run.

    **Why the halves differ** (NEU-1532, D-1532.3). Once a film has opened, the only beats left
    for it are home media and streaming: a trailer is no longer news, and a US digital date
    is — but the refresh phase stopped reading the film at release, so nothing
    else would ever see one arrive. The split is `in_play_clause`, the refresh phase's own
    notion of released, so each film is read by exactly one of the two.

    The provider pass runs first deliberately: it tombstones the ids TMDB has deleted, and
    `poll_set_clause` drops a tombstoned film, so the later passes do not re-ask for them.

    No phase finalizes — the status, the error and the detail line belong to whoever opened the
    run (§6.2). The run fails if *any* phase aborted, and reports every clause whatever
    happened, so a green providers pass never hides a later pass that gave up.

    Note that every phase calls `record_progress` against the one run row, so this run's
    `items_processed` counts *reads* rather than films — roughly twice the size of the working
    set. That is what the counter is for (it is the heartbeat's liveness signal, and each read
    is a unit of work that can fail on its own); the per-phase totals are on the detail line.
    """
    try:
        async with TMDBClient.from_settings(settings) as client:
            # One `today` for every phase, read once: a run that straddles midnight must not
            # select two different working sets, or split one set into halves that overlap.
            today = date.today()
            polled = await run_provider_poll(
                session_factory=_session_factory,
                client=client,
                run_id=run_id,
                today=today,
                min_age_days=settings.provider_poll_min_age_days,
                max_age_days=settings.provider_poll_max_age_days,
                failure_threshold=settings.ingest_consecutive_failure_threshold,
            )
            dated = await run_release_date_poll(
                session_factory=_session_factory,
                client=client,
                run_id=run_id,
                today=today,
                min_age_days=settings.provider_poll_min_age_days,
                max_age_days=settings.provider_poll_max_age_days,
                excluded_statuses=settings.tmdb_excluded_statuses,
                failure_threshold=settings.ingest_consecutive_failure_threshold,
            )
            videos = await run_video_poll(
                session_factory=_session_factory,
                client=client,
                run_id=run_id,
                today=today,
                min_age_days=settings.provider_poll_min_age_days,
                max_age_days=settings.provider_poll_max_age_days,
                excluded_statuses=settings.tmdb_excluded_statuses,
                failure_threshold=settings.ingest_consecutive_failure_threshold,
            )
        # Inside the `try`, for the reason `run_sweep_stage` gives: the write that finalizes
        # has to be covered by the same net as the work it reports on.
        aborted = polled.aborted or dated.aborted or videos.aborted
        async with SessionLocal() as s:
            await finalize_run(
                s,
                run_id,
                status="failed" if aborted else "succeeded",
                error=polled.abort_error or dated.abort_error or videos.abort_error,
                detail="; ".join(
                    (
                        providers_detail(polled),
                        release_dates_detail(dated),
                        videos_detail(videos),
                    )
                ),
            )
            await s.commit()
    except Exception as e:
        log.exception("provider poll crashed")
        await _finalize_failed(run_id, e)


async def run_notify_stage(run_id: UUID, settings: Settings) -> None:
    """The M7 notify slot against one run row (D-31): decide what every user is owed about the
    events published since the last successful notify run, and queue it for the digest.

    The decision pass alone. It writes `queued` digest rows and commits them; the digest slots
    (`run_digest_stage`) mail them on each reader's cadence (ADR-0021). The pass does not
    finalize, because the status, the error and the detail line belong to whoever opened the
    run (§6.2).
    """
    try:
        # No `today`, no status set and no age bound: since M3 the pass reads the timeline's own
        # clause, which has no window to bound (EF-3, NEU-1437). `PROVIDER_POLL_MAX_AGE_DAYS`
        # still reaches the digest slate and the provider poll, through their own callers.
        decided = await run_notify_pass(
            session_factory=_session_factory,
            run_id=run_id,
            free_follow_limit=settings.free_follow_limit,
            failure_threshold=settings.ingest_consecutive_failure_threshold,
        )
        # Inside the `try`, for the reason `run_sweep_stage` gives: the write that finalizes
        # has to be covered by the same net as the work it reports on.
        async with SessionLocal() as s:
            await finalize_run(
                s,
                run_id,
                status="failed" if decided.aborted else "succeeded",
                error=decided.abort_error,
                detail=notify_detail(decided),
            )
            await s.commit()
    except Exception as e:
        log.exception("notify pass crashed")
        await _finalize_failed(run_id, e)


async def run_digest_stage(run_id: UUID, settings: Settings, cadence: DigestCadence) -> None:
    """The M7 digest slot for one cadence against one run row (D-33): mail every user on that
    cadence their queued digest rows — and their slate, weekly or on `SLATE_WEEKDAY` (DC-2).

    One phase, and no watermark: the backlog is the `queued` rows themselves, so a failed run
    leaves exactly what did not go out for the next slot. The same division of labour as the
    notify slot — the pass does not finalize, because the status, the error and the detail
    line belong to whoever opened the run (§6.2).
    """
    try:
        async with MailGateway(settings) as mailer:
            sent = await send_digests(
                session_factory=_session_factory,
                run_id=run_id,
                cadence=cadence,
                today=date.today(),
                mailer=mailer,
                settings=settings,
                failure_threshold=settings.ingest_consecutive_failure_threshold,
            )
        # Inside the `try`, for the reason `run_sweep_stage` gives: the write that finalizes
        # has to be covered by the same net as the work it reports on.
        async with SessionLocal() as s:
            await finalize_run(
                s,
                run_id,
                status="failed" if sent.aborted else "succeeded",
                error=sent.abort_error,
                detail=digest_detail(sent),
            )
            await s.commit()
    except Exception as e:
        log.exception("digest pass crashed")
        await _finalize_failed(run_id, e)


async def run_purge_stage(run_id: UUID, settings: Settings) -> None:
    """The purge slot against one run row (AM-22): remove every account past its purge date,
    then every one never verified in time (FT-22), then every expired session, then the waitlist
    once its launch notice is 29 days old (WL-15), then reconcile the subscription mirror with
    Stripe (SB-18), then send the renewal notices that are due (SB-20).

    Ends `failed` when any account failed to purge, though the others and the sessions still
    went: each failure is an account kept past the date its owner was told, which is what the
    deadman is for. Ends `failed` too when the reconcile changed anyone's access or could not
    read a subscription, and when a renewal notice went out late or not at all. Without a Stripe
    key there is no reconcile and there are no notices. The passes do not finalize, for the notify
    slot's reason.
    """
    try:
        async with open_stripe(settings) as stripe:
            purged = await run_purge_pass(
                session_factory=_session_factory,
                run_id=run_id,
                stripe=stripe,
                unverified_purge_days=settings.unverified_purge_days,
            )
            errors = [purged.error]
            details = [purge_detail(purged)]
            if stripe is not None:
                reconciled = await run_reconcile_pass(
                    session_factory=_session_factory,
                    run_id=run_id,
                    stripe=stripe,
                    grace_days=settings.billing_grace_days,
                    failure_threshold=settings.ingest_consecutive_failure_threshold,
                )
                errors.append(reconciled.error)
                details.append(reconcile_detail(reconciled))
                # Whatever the reconcile met: a notice has one lawful day, and the mirror is right
                # unless an event was lost.
                async with MailGateway(settings) as mailer:
                    notified = await run_renewal_notice_pass(
                        session_factory=_session_factory,
                        run_id=run_id,
                        mailer=mailer,
                        settings=settings,
                        failure_threshold=settings.ingest_consecutive_failure_threshold,
                    )
                errors.append(notified.error)
                details.append(renewal_notice_detail(notified))
        error = "; ".join(e for e in errors if e is not None) or None
        # Inside the `try`, for the reason `run_sweep_stage` gives: the write that finalizes
        # has to be covered by the same net as the work it reports on.
        async with SessionLocal() as s:
            await finalize_run(
                s,
                run_id,
                status="failed" if error is not None else "succeeded",
                error=error,
                detail="; ".join(details),
            )
            await s.commit()
    except Exception as e:
        log.exception("purge job crashed")
        await _finalize_failed(run_id, e)


async def run_images_stage(run_id: UUID, settings: Settings) -> None:
    """The images slot against one run row (NEU-3106): store what the catalog names and the
    bucket lacks, until done or out of budget.

    Ends `succeeded` whatever single files did. It ends `failed` when the pass crashes (a
    bucket that cannot be listed included), or when the pass finishes but `images_failure` finds
    coverage under `IMAGES_MIN_COVERAGE` or a file the catalog names older than
    `IMAGES_MAX_AGE_DAYS` (NEU-3107, spec §6.4): the reason is the run's error, so the deadman
    goes down with it. The detail is written either way. Running out of budget is a normal end,
    said in the detail line. The pass does not finalize, for the notify slot's reason.
    """
    try:
        async with http_client() as http:
            result = await run_images_pass(
                session_factory=_session_factory,
                run_id=run_id,
                store=r2_store(settings),
                http=http,
                rate_per_second=settings.images_rate_per_second,
                budget_seconds=settings.images_run_budget_minutes * 60,
                renew_after_days=settings.images_renew_after_days,
                max_renewals=settings.images_max_renewals_per_run,
            )
        # Inside the `try`, for the reason `run_sweep_stage` gives: the write that finalizes
        # has to be covered by the same net as the work it reports on.
        async with SessionLocal() as s:
            failure = images_failure(
                result,
                min_coverage=settings.images_min_coverage,
                max_age_days=settings.images_max_age_days,
            )
            if failure:
                log.error("images run fails its own check: %s", failure)
            await finalize_run(
                s,
                run_id,
                status="failed" if failure else "succeeded",
                error=failure,
                detail=images_detail(result),
            )
            await s.commit()
    except Exception as e:
        log.exception("images pass crashed")
        await _finalize_failed(run_id, e)


class StageOutcome(NamedTuple):
    """A tracked stage's terminal `status` (`succeeded` / `failed` / `cancelled`) and the
    `error` its runner recorded, if any."""

    kind: str
    status: str
    error: str | None

    @property
    def failure_message(self) -> str:
        """The deadman's `msg` for this outcome: the stage, how it ended, and the first line
        of its recorded error."""
        message = f"{self.kind} ended {self.status}"
        first_line = (self.error or "").strip().splitlines()
        return f"{message}: {first_line[0]}" if first_line else message


async def _run_tracked_stage(kind: str, runner: StageRunner, settings: Settings) -> StageOutcome:
    """Open a run of `kind`, execute `runner` to completion (it finalizes its own run), and
    return the run's terminal status and recorded error."""
    async with SessionLocal() as s:
        run_id = await create_run(s, kind=kind)
        await s.commit()
    await runner(run_id, settings)
    async with SessionLocal() as s:
        status, error = (
            await s.execute(select(IngestRun.status, IngestRun.error).where(IngestRun.id == run_id))
        ).one()
    log.info("%s run %s finished: %s", kind, run_id, status)
    return StageOutcome(kind, status, error)


# Kuma stores the message whole; a traceback's worth of it helps nobody in an alert.
MAX_PING_MESSAGE = 250


async def _ping(
    url: SecretStr | None,
    status: Literal["up", "down"],
    msg: str,
    *,
    duration_ms: int | None = None,
) -> None:
    """Best-effort Uptime Kuma push: `GET {url}?status=…&msg=…[&ping=…]` (NEU-1582).

    No-op when `url` is unset; a ping failure is logged and swallowed so it never affects the
    pipeline's own outcome. The params replace any query string already on `url`, so a push
    URL pasted from Kuma with its default `?status=up&msg=OK&ping=` still works.

    `url` arrives as a `SecretStr` and is unwrapped only here, because its path is the
    monitor's push token: no caller's frame holds it in clear text, and the warning below logs
    it masked (NEU-3008).
    """
    push = secret_value(url)
    if push is None:
        return
    params = {"status": status, "msg": msg[:MAX_PING_MESSAGE]}
    if duration_ms is not None:
        params["ping"] = str(duration_ms)
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            await client.get(httpx.URL(push).copy_with(params=params))
    except Exception:
        log.warning("deadman ping to %s failed", url, exc_info=True)


def _exception_summary(exc: BaseException) -> str:
    """The deadman's `msg` for a crash: the exception type and the first line of its text."""
    lines = str(exc).strip().splitlines()
    return f"{type(exc).__name__}: {lines[0]}" if lines else type(exc).__name__


@asynccontextmanager
async def _pings_down_on_crash(url: SecretStr | None) -> AsyncIterator[None]:
    """Ping `url` down with the exception's summary if the body raises, then re-raise.

    A stage that fails *inside* its runner finalizes its run `failed` and reaches the deadman
    through the run's status. This covers the rest — the stale-run cleanup, the run insert,
    the status read-back — which leave no row to speak for them. Without it a crash there
    would surface only as the push monitor's interval expiring.
    """
    try:
        yield
    except Exception as e:
        await _ping(url, "down", _exception_summary(e))
        raise


async def _ping_up(url: SecretStr | None, started: float) -> None:
    """Report success, with the milliseconds since `started` (a `time.monotonic()` reading)."""
    await _ping(url, "up", "ok", duration_ms=round((time.monotonic() - started) * 1000))


# The modes a scheduled job runs, in the order `_run_mode`'s usage error names them. Exported:
# the Prefect deployments table names a mode in every row, and the app's suite checks each one
# is here (`tests/unit/test_orchestration_deployments.py`, project spec §4.7). Not
# `raise-test-error`, which no schedule runs: it is the runbook's proof of the crash path.
MODES: tuple[str, ...] = (
    "daily",
    "hourly",
    "sweep",
    "providers",
    "notify",
    "digest",
    "purge",
    "images",
)

# The modes that reach no model, and so are exempted from the LLM-routing guard in `main` and the
# mail guard beside it — see the comment there. Membership is a property of what a mode *does*,
# not of its schedule: `providers` joins the sweep because the D-27 poll is TMDB reads and
# catalog writes end to end (NEU-1374), and `notify` because it only decides and queues since
# ADR-0021 retired the alert mail, and `purge` because it deletes rows (AM-22) and calls Stripe
# (NEU-3412, NEU-3413), though it does send the renewal notices (NEU-3420) and so has the mail
# guard to itself further down, and `images` because it only copies files from TMDB to a bucket
# (NEU-3106). The `digest` slots do not join it: they are what mails.
_NO_MODEL_CALL_MODES = frozenset({"sweep", "providers", "notify", "purge", "images"})

# Every scheduled job's deadman, by mode and cadence: what the schema check pings, since it runs
# before a job's own runner has read its setting (NEU-2656). Only `digest` has a cadence.
_DEADMANS: dict[tuple[str, DigestCadence | None], Callable[[Settings], SecretStr | None]] = {
    ("daily", None): lambda s: s.healthcheck_daily_url,
    ("hourly", None): lambda s: s.healthcheck_hourly_url,
    ("sweep", None): lambda s: s.healthcheck_sweep_url,
    ("providers", None): lambda s: s.healthcheck_providers_url,
    ("notify", None): lambda s: s.healthcheck_notify_url,
    ("digest", "daily"): lambda s: s.healthcheck_digest_daily_url,
    ("digest", "weekly"): lambda s: s.healthcheck_digest_weekly_url,
    ("purge", None): lambda s: s.healthcheck_purge_url,
    ("images", None): lambda s: s.healthcheck_images_url,
}


def _deadman(settings: Settings, mode: str, cadence: DigestCadence | None) -> SecretStr | None:
    return _DEADMANS[(mode, cadence)](settings)


# Daily chain: TMDB refresh → feeds → LLM link/cluster → summarize. The `feeds` step is the
# same pass `run_hourly` makes (AF-13); the daily chain keeps it so link sees fresh stories.
# Its link run carries the recheck (NEU-3057, ADR-0037).
# Lambdas (not bare references) so each runner is resolved from module globals at call time
# — keeps the sequence uniformly monkeypatchable.
_DAILY_STAGES: list[tuple[str, StageRunner]] = [
    ("tmdb", lambda rid, s: run_tmdb_stage(rid, s)),
    ("feeds", lambda rid, s: run_feeds_stage(rid, s)),
    ("link", lambda rid, s: run_link_stage(rid, s, recheck=True)),
    ("synthesize", lambda rid, s: run_synthesize_stage(rid, s)),
]

# Hourly chain (NEU-3057): the same feeds pass, then link and synthesize without the recheck,
# so the hour's stories are published within the hour.
_HOURLY_STAGES: list[tuple[str, StageRunner]] = [
    ("feeds", lambda rid, s: run_feeds_stage(rid, s)),
    ("link", lambda rid, s: run_link_stage(rid, s)),
    ("synthesize", lambda rid, s: run_synthesize_stage(rid, s)),
]

# The stages that run under the link lock (`ingest/link_lock.py`): from the first to the last,
# in one hold, so no other job's link or synthesize run starts between them.
_LOCKED_STAGES = frozenset({"link", "synthesize"})


async def _clear_stale_runs(settings: Settings) -> None:
    """Cancel runs orphaned by a crash, a restart, or a killed scheduled task, before this
    task opens its own.

    The app's lifespan runs the same cleanup, but under Coolify that fires only on deploy —
    so before this, a run orphaned at 05:00 sat `running` until the next release. On
    2026-08-11 one had to be cancelled by hand. Running it from every scheduled task means
    the hourly slot clears an orphan within the hour (NEU-1117).

    Safe to run from a task that may overlap a live sweep only because expiry is
    heartbeat-based: a sweep in its silent enumerate stretch is still ticking
    `last_progress_at`, so it is not an orphan. Best-effort — a cleanup that fails must not
    cost the pipeline its run.
    """
    try:
        async with SessionLocal() as s:
            cancelled = await mark_stale_runs_cancelled(
                s, stale_after_minutes=settings.ingest_stale_run_minutes
            )
            await s.commit()
        if cancelled:
            log.warning("cancelled %d stale run(s) before starting", cancelled)
    except Exception:
        log.exception("stale-run cleanup failed; continuing")


async def _run_chain(
    name: str,
    stages: list[tuple[str, StageRunner]],
    settings: Settings,
    deadman: SecretStr | None,
    *,
    wait_for_lock: bool,
) -> bool:
    """Run `stages` sequentially, fail-fast, taking the link lock before the first of
    `_LOCKED_STAGES` and holding it to the end. Returns True iff every stage it ran succeeded.
    Pings `deadman` up on success, down on failure.

    With `wait_for_lock` the chain waits for the lock. Without, a taken lock skips the locked
    stages and the chain succeeds: another job is linking the same stories."""
    started = time.monotonic()
    async with _pings_down_on_crash(deadman), AsyncExitStack() as stack:
        await _clear_stale_runs(settings)
        locked = False
        for kind, runner in stages:
            if kind in _LOCKED_STAGES and not locked:
                if not await stack.enter_async_context(link_lock(wait=wait_for_lock)):
                    log.info("%s pipeline skips link and synthesize: another job holds them", name)
                    break
                locked = True
            outcome = await _run_tracked_stage(kind, runner, settings)
            if outcome.status != "succeeded":
                log.error("%s pipeline aborting: %s stage ended %s", name, kind, outcome.status)
                await _ping(deadman, "down", outcome.failure_message)
                return False
        log.info("%s pipeline succeeded", name)
        await _ping_up(deadman, started)
        return True


async def run_daily(settings: Settings) -> bool:
    """Run the full daily chain sequentially, fail-fast, waiting for the link lock before its
    link stage. Returns True iff every stage succeeded. Pings the daily deadman up on success,
    down on failure."""
    return await _run_chain(
        "daily", _DAILY_STAGES, settings, settings.healthcheck_daily_url, wait_for_lock=True
    )


async def run_hourly(settings: Settings) -> bool:
    """Run the hourly chain: feeds, then link and synthesize unless another job holds the link
    lock (NEU-3057). Returns True iff every stage it ran succeeded. Pings the hourly deadman up
    on success, down on failure."""
    return await _run_chain(
        "hourly", _HOURLY_STAGES, settings, settings.healthcheck_hourly_url, wait_for_lock=False
    )


async def run_sweep(settings: Settings) -> bool:
    """Run the undated-film sweep on its own run kind. Returns True iff it succeeded.
    Pings the sweep deadman up on success, down on failure."""
    started = time.monotonic()
    async with _pings_down_on_crash(settings.healthcheck_sweep_url):
        await _clear_stale_runs(settings)
        outcome = await _run_tracked_stage(
            "sweep", lambda rid, s: run_sweep_stage(rid, s), settings
        )
        if outcome.status != "succeeded":
            log.error("sweep pipeline failed: ended %s", outcome.status)
            await _ping(settings.healthcheck_sweep_url, "down", outcome.failure_message)
            return False
        log.info("sweep pipeline succeeded")
        await _ping_up(settings.healthcheck_sweep_url, started)
        return True


async def run_providers(settings: Settings) -> bool:
    """Run the watch-provider poll on its own run kind. Returns True iff it succeeded.
    Pings the providers deadman up on success, down on failure."""
    started = time.monotonic()
    async with _pings_down_on_crash(settings.healthcheck_providers_url):
        await _clear_stale_runs(settings)
        outcome = await _run_tracked_stage(
            "providers", lambda rid, s: run_providers_stage(rid, s), settings
        )
        if outcome.status != "succeeded":
            log.error("provider poll failed: ended %s", outcome.status)
            await _ping(settings.healthcheck_providers_url, "down", outcome.failure_message)
            return False
        log.info("provider poll succeeded")
        await _ping_up(settings.healthcheck_providers_url, started)
        return True


async def run_notify(settings: Settings) -> bool:
    """Run the notification decision pass on its own run kind. Returns True iff it succeeded.
    Pings the notify deadman up on success, down on failure."""
    started = time.monotonic()
    async with _pings_down_on_crash(settings.healthcheck_notify_url):
        await _clear_stale_runs(settings)
        outcome = await _run_tracked_stage(
            "notify", lambda rid, s: run_notify_stage(rid, s), settings
        )
        if outcome.status != "succeeded":
            log.error("notify pass failed: ended %s", outcome.status)
            await _ping(settings.healthcheck_notify_url, "down", outcome.failure_message)
            return False
        log.info("notify pass succeeded")
        await _ping_up(settings.healthcheck_notify_url, started)
        return True


def _digest_deadman(settings: Settings, cadence: DigestCadence) -> SecretStr | None:
    if cadence == "daily":
        return settings.healthcheck_digest_daily_url
    return settings.healthcheck_digest_weekly_url


async def run_digest(settings: Settings, cadence: DigestCadence) -> bool:
    """Run the digest sender for one cadence on its own run kind. Returns True iff it
    succeeded. Pings that cadence's deadman up on success, down on failure."""
    deadman = _digest_deadman(settings, cadence)
    started = time.monotonic()
    async with _pings_down_on_crash(deadman):
        await _clear_stale_runs(settings)
        outcome = await _run_tracked_stage(
            DIGEST_RUN_KIND, lambda rid, s: run_digest_stage(rid, s, cadence), settings
        )
        if outcome.status != "succeeded":
            log.error("%s digest failed: ended %s", cadence, outcome.status)
            await _ping(deadman, "down", outcome.failure_message)
            return False
        log.info("%s digest succeeded", cadence)
        await _ping_up(deadman, started)
        return True


async def run_purge(settings: Settings) -> bool:
    """Run the purge on its own run kind. Returns True iff it succeeded.
    Pings the purge deadman up on success, down on failure."""
    started = time.monotonic()
    async with _pings_down_on_crash(settings.healthcheck_purge_url):
        await _clear_stale_runs(settings)
        outcome = await _run_tracked_stage(
            PURGE_RUN_KIND, lambda rid, s: run_purge_stage(rid, s), settings
        )
        if outcome.status != "succeeded":
            log.error("purge failed: ended %s", outcome.status)
            await _ping(settings.healthcheck_purge_url, "down", outcome.failure_message)
            return False
        log.info("purge succeeded")
        await _ping_up(settings.healthcheck_purge_url, started)
        return True


async def run_images(settings: Settings) -> bool:
    """Run the images job on its own run kind. Returns True iff it succeeded.
    Pings the images deadman up on success, down on failure."""
    started = time.monotonic()
    async with _pings_down_on_crash(settings.healthcheck_images_url):
        await _clear_stale_runs(settings)
        outcome = await _run_tracked_stage(
            IMAGES_RUN_KIND, lambda rid, s: run_images_stage(rid, s), settings
        )
        if outcome.status != "succeeded":
            log.error("images failed: ended %s", outcome.status)
            await _ping(settings.healthcheck_images_url, "down", outcome.failure_message)
            return False
        log.info("images succeeded")
        await _ping_up(settings.healthcheck_images_url, started)
        return True


# The schema check's deadman message, the same words on every job's monitor (spec §4.3).
SCHEMA_MISMATCH = "the image and the schema disagree: redeploy the worker"


async def _refuses_on_a_schema_mismatch(settings: Settings, deadman: SecretStr | None) -> bool:
    """Ping `deadman` down and return True when the database's revision is not this image's head.

    In either direction: an image behind the schema runs old code against new tables, and one
    ahead of it runs new code against tables the API has not migrated yet. A crash here (a
    database that does not answer) pings down with its summary and escapes, like any crash
    before a run row exists.
    """
    async with _pings_down_on_crash(deadman):
        mismatch = await find_mismatch(settings.database_url)
    if mismatch is None:
        return False
    log.error("%s (%s)", SCHEMA_MISMATCH, mismatch)
    await _ping(deadman, "down", SCHEMA_MISMATCH)
    return True


class PipelineTestError(RuntimeError):
    """Raised by the `raise-test-error` mode. Its own type, so Bugsink groups every trigger into
    one issue that no real failure can be mistaken for."""


@contextmanager
def _reports_crashes(mode: str) -> Iterator[None]:
    """Tag every event raised inside with `pipeline_mode`, report an exception that escapes,
    and flush before the process exits.

    The tag sits on an isolation scope entered before `asyncio.run`, which copies the context into
    its task, so `_finalize_failed`'s capture carries it too. The re-raised exception reaches
    Sentry's excepthook as well; its dedupe integration drops the second sighting.
    """
    with sentry_sdk.isolation_scope() as scope:
        scope.set_tag("pipeline_mode", mode)
        try:
            yield
        except Exception as e:
            sentry_sdk.capture_exception(e)
            raise
        finally:
            sentry_sdk.flush()


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    mode = argv[0] if argv else "daily"
    # The one mode with an argument, checked before any validation runs: a typo here is a
    # usage error, not a configuration one, and should say so without touching the database.
    cadence: DigestCadence | None = None
    if mode == "digest":
        given = argv[1] if len(argv) > 1 else None
        if given not in SEND_CADENCES:
            print(
                f"digest needs a cadence: expected 'daily' or 'weekly', got {given!r}",
                file=sys.stderr,
            )
            return 2
        cadence = given
    settings = get_settings()
    configure_logging(settings.log_level)
    # After logging, so its startup line is emitted — the same release and environment
    # resolution as the API, so a task's crash and the API's errors name the same build.
    init_sentry(integrations=pipeline_integrations())
    with _reports_crashes(mode):
        return _run_mode(argv, mode, cadence, settings)


def _run_mode(argv: list[str], mode: str, cadence: DigestCadence | None, settings: Settings) -> int:
    if mode == "raise-test-error":
        # Before the guards below, so the proof does not depend on the rest of the config.
        raise PipelineTestError(
            "upmovies.pipeline_run.raise-test-error: deliberate test error (NEU-1623)"
        )
    if mode not in MODES:
        expected = ", ".join(repr(m) for m in MODES[:-1])
        print(f"unknown mode {mode!r}: expected {expected} or {MODES[-1]!r}", file=sys.stderr)
        return 2
    # Before every guard and every run row (NEU-2656, spec §4.3): an image that disagrees with
    # the schema runs nothing, so nothing it would read or write can be wrong. In an event loop
    # of its own, ahead of the job's, so a refusal never builds the job at all.
    if asyncio.run(_refuses_on_a_schema_mismatch(settings, _deadman(settings, mode, cadence))):
        return 1
    # The same guard the app's lifespan runs, for the process that actually pays for the
    # failure: a scheduled task is a separate `python -m upmovies.pipeline_run` invocation,
    # so the app having booted proves nothing about the env this one was handed (AGENTS.md's
    # "a long-running container holds the env it was created with"). Checked before the first
    # run row exists, so an unroutable stage costs no half-published run (NEU-981).
    # Except for the modes that make no model calls: failing one on an unrelated LLM
    # routing typo would re-introduce exactly the shared failure mode §6.1 keeps them out of
    # the daily chain to avoid, and it would surface only as deadman silence.
    # The mail configuration rides on the same guard, and inherits that exemption for the
    # same reason: those modes are deliberately outside the daily chain's shared failure modes
    # (§6.1), and failing one on a setting it never reads would put it back inside them.
    # The `digest` slots *do* send mail and are deliberately not exempt: discovering a
    # missing RESEND_API_KEY at boot is a task that does not start, where discovering it
    # partway through is a backlog half-converted into `failed` rows.
    if mode not in _NO_MODEL_CALL_MODES:
        validate_stage_configuration(settings)
        validate_mail_configuration(settings)
        validate_arrangement_configuration(settings)
    # Unconditional, and so deliberately outside the exemption above: this one is the sweep's
    # *own* configuration (NEU-1368). The exemption exists so an unrelated LLM or mail typo
    # cannot fail the one mode that is kept out of the daily chain's shared failure modes —
    # it is not a general licence for the sweep to start unchecked, and a quarantine window
    # wider than the rolling lookback is a sweep that silently stops carding attachments.
    #
    # Here and **not** in the app's lifespan, unlike the three guards above it. The API never
    # runs the sweep, so refusing its boot over this would trade the website for a batch
    # setting it does not read. This process is the one that pays, and `hourly` runs it every
    # hour, on the Prefect worker (NEU-2659) — so a bad value in the worker's environment
    # surfaces within the hour as a failed job and a silent hourly push monitor, which is the
    # alerting path, with the site still up.
    validate_sweep_configuration(settings)
    # The images job's own, and only its: the endpoint and keys are read by no other mode and
    # not by the API. Here, with the guards above, so a worker started without them fails at
    # once and loudly, not at the first call of an hour-long run.
    if mode == "images":
        validate_images_configuration(settings)
    # The purge's, for the same reason: it is the job the billing spec gives the Stripe steps
    # (SB-13, SB-18, SB-20), and no other mode reads these settings. Not in the exempted block
    # above, which skips the purge and would let a missing Stripe key stop the news instead. The
    # mail configuration too, for the renewal notices (SB-20), but only with the Stripe key they
    # need: without one the purge mails nobody, and a mail typo must not keep an account past its
    # date.
    if mode == "purge":
        validate_billing_configuration(settings)
        if secret_value(settings.stripe_secret_key) is not None:
            validate_mail_configuration(settings)
    if mode == "daily":
        job = run_daily(settings)
    elif mode == "hourly":
        job = run_hourly(settings)
    elif mode == "sweep":
        job = run_sweep(settings)
    elif mode == "providers":
        job = run_providers(settings)
    elif mode == "notify":
        job = run_notify(settings)
    elif mode == "digest":
        assert cadence is not None  # checked above, before validation
        job = run_digest(settings, cadence)
    elif mode == "purge":
        job = run_purge(settings)
    elif mode == "images":
        job = run_images(settings)
    else:  # the usage check above admits only the modes in `MODES`
        raise AssertionError(f"no arm for mode {mode!r}")
    # One span per scheduled task, current before `asyncio.run` so every task it starts
    # inherits it: the span `_finalize_failed` records a crashed stage on. A no-op unless the
    # task's command is wrapped in `opentelemetry-instrument` (README, errors and observability).
    with _tracer.start_as_current_span(f"pipeline_run {' '.join(argv) or mode}"):
        ok = asyncio.run(job)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
