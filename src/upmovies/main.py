from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.middleware.gzip import GZipMiddleware

from upmovies.app.rate_limit import (
    RateLimited,
    rate_limited_handler,
    validate_rate_limit_configuration,
)
from upmovies.billing.gateway import StripeGateway, validate_billing_configuration
from upmovies.config import Settings, get_settings, secret_value
from upmovies.db import SessionLocal
from upmovies.ingest.runs import mark_stale_runs_cancelled
from upmovies.link.arrangement import validate_arrangement_configuration
from upmovies.llm import validate_stage_configuration
from upmovies.logging_config import configure_logging
from upmovies.mail import MailGateway, validate_mail_configuration
from upmovies.overload import InFlightCap, pool_exhausted_handler
from upmovies.routers import (
    admin_runs,
    auth,
    billing,
    credit_holds_admin,
    debug_admin,
    digest,
    digest_admin,
    feeds_admin,
    follows,
    health,
    imports,
    imports_tmdb,
    ingest_admin,
    invites_admin,
    me,
    me_billing,
    me_calendar,
    me_sessions,
    me_waitlist,
    moderation_admin,
    public,
    resolution_admin,
    timeline,
    user_settings,
    users_admin,
    waitlist,
    waitlist_admin,
)
from upmovies.telemetry import init_sentry


async def run_startup_cleanup(session: AsyncSession, stale_after_minutes: int) -> int:
    """Cancel runs left `running` by a crash/restart so they don't block forever."""
    return await mark_stale_runs_cancelled(session, stale_after_minutes=stale_after_minutes)


@asynccontextmanager
async def _stripe_gateway(settings: Settings) -> AsyncIterator[StripeGateway | None]:
    """The process's Stripe gateway, or None without a key. Asks for the key and not for
    `BILLING_ENABLED`: the webhook works while selling is off (SB-16)."""
    if secret_value(settings.stripe_secret_key) is None:
        yield None
        return
    async with StripeGateway(settings) as stripe:
        yield stripe


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    # Before anything else, and before the app can serve: a stage routed at a
    # `(provider, model)` with no rates entry or no credential is a container that must not
    # start (NEU-981, spec §7). Left to the run, the same fault surfaces as a `KeyError`
    # partway through a nightly publish, after the stages have already committed part of
    # their work. `pipeline_run.main` runs the same check for its own sake — the scheduled
    # tasks are a separate process, and this lifespan is not on their path.
    validate_stage_configuration(settings)
    # And the same guard for the mail configuration (NEU-1338, D-30). It is the stronger case
    # of the two: an LLM stage discovered unroutable mid-run loses a nightly publish, while a
    # mail credential discovered mid-signup loses it *after* the user row is committed and
    # before the verification mail exists — a state the account flow cannot retry out of.
    validate_mail_configuration(settings)
    # And the buckets (NEU-1344, D-19). Cheapest of the three — it parses six strings and
    # reaches nothing — but the same argument: a malformed limit is either no limit at all or
    # a route that refuses everybody, and neither is a thing to discover from traffic.
    validate_rate_limit_configuration(settings)
    # And the link arrangement (NEU-3047): `/admin/ingest/link` runs the link stage in this
    # process, so a `LINK_ARRANGEMENT` that cannot run is refused here too. No network call:
    # the API's deploy never waits on the inference service.
    validate_arrangement_configuration(settings)
    # And billing (SB-16): selling with a Stripe setting missing would show a visitor a price
    # and then fail their checkout, or take their money and never hear of it.
    validate_billing_configuration(settings)
    async with SessionLocal() as session:
        await run_startup_cleanup(session, stale_after_minutes=settings.ingest_stale_run_minutes)
        await session.commit()
    # One of each gateway for the process, not one per request: each owns an httpx connection
    # pool, and the pool is the whole reason not to build one per signup or per webhook. Hung
    # off `app.state` rather than a module global so `deps.get_mailer` and `deps.get_stripe` can
    # reach them from the request and a test can put its own there — and so that this
    # `async with` is what closes the pools on shutdown.
    async with MailGateway(settings) as mailer, _stripe_gateway(settings) as stripe:
        app.state.mailer = mailer
        app.state.stripe = stripe
        try:
            yield
        finally:
            # Cleared, not just closed. `app` is a module-level singleton, so a closed gateway
            # left here outlives the lifespan that owned it — and `deps.get_mailer` only
            # checks for None, so the next caller would get the `RuntimeError` from a closed
            # gateway instead of the `mail_unavailable` 500 that says what to do about it.
            app.state.mailer = None
            app.state.stripe = None


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)
    # After logging, so its startup line is emitted; before the app exists, so the integrations
    # see it constructed.
    init_sentry()
    app = FastAPI(title="upmovies-backend", lifespan=lifespan)
    # The in-flight cap (NEU-2285, ADR-0028): past `MAX_IN_FLIGHT_REQUESTS` a request is shed
    # with the overload 503 before routing, so a burst can't push the event loop so far behind
    # that `/healthz` misses its deadline and Traefik drops the container. Added *first*, which
    # puts it innermost of the three: CORS still answers preflights and stamps the shed 503,
    # and gzip still wraps it. `overload.py` covers the logging and Bugsink cap.
    app.add_middleware(InFlightCap, limit=settings.max_in_flight_requests)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-CSRF-Token"],
        # The web app is another origin, so a header outside the CORS safelist is invisible to
        # its scripts unless named here. The data export's filename travels in this one
        # (AM-10, NEU-2605).
        expose_headers=["Content-Disposition"],
    )
    # Every response of 1 KB or more goes out gzipped to a client that accepts it (NEU-1451).
    # Added for `GET /me/follows`, which is unpaginated by decision and whose payload, not its
    # query time, is what a user on a real connection feels: 1.58 MB becomes 0.19 MB at 5,000
    # follows. The feed, timeline, calendar and iCal feed benefit on the same terms.
    #
    # BREACH, before anyone lowers the floor: the attack needs a secret and attacker-controlled
    # input reflected into the *same* compressed body. The one response here that carries a
    # secret is `GET /me` (the CSRF token, NEU-1382), and it reflects nothing from the request —
    # its body is the account row. `minimum_size=1024` also keeps that small body out of the
    # compressor altogether, as belt and braces; a route that ever puts a token next to echoed
    # input must be exempted, not left to the floor.
    #
    # Level 6, not Starlette's default 9: on a 3 MB follows list 9 cost ~115 ms of CPU against
    # ~30 ms for 6, for 2% fewer bytes (`scripts/bench_follows.py`).
    app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=6)
    # The 429 the rate-limit dependency raises. A handler rather than an `HTTPException`
    # because the body carries the bucket and the wait alongside the detail string, and
    # FastAPI's own handler renders only `{"detail": ...}` (`app/rate_limit.py`).
    app.add_exception_handler(RateLimited, rate_limited_handler)
    # And the 503 for a pool checkout timeout (NEU-2271, ADR-0028): overload is retryable,
    # not a server fault, on every route. `overload.py` covers the logging and Bugsink cap.
    app.add_exception_handler(PoolTimeout, pool_exhausted_handler)
    app.include_router(health.router)
    app.include_router(ingest_admin.router)
    app.include_router(admin_runs.router)
    app.include_router(credit_holds_admin.router)
    app.include_router(debug_admin.router)
    app.include_router(digest_admin.router)
    app.include_router(feeds_admin.router)
    app.include_router(invites_admin.router)
    app.include_router(moderation_admin.router)
    app.include_router(resolution_admin.router)
    app.include_router(users_admin.router)
    app.include_router(waitlist_admin.router)
    app.include_router(auth.router)
    app.include_router(me.router)
    app.include_router(follows.router)
    app.include_router(user_settings.router)
    app.include_router(imports.router)
    app.include_router(imports_tmdb.router)
    app.include_router(timeline.router)
    app.include_router(me_billing.router)
    app.include_router(me_calendar.router)
    app.include_router(me_sessions.router)
    app.include_router(me_waitlist.router)
    app.include_router(digest.router)
    app.include_router(waitlist.router)
    app.include_router(billing.router)
    app.include_router(public.router)
    return app


app = create_app()
