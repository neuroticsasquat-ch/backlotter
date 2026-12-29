from datetime import UTC, datetime, timedelta

import pytest
from pydantic import SecretStr
from sqlalchemy import select

from tests.fixtures.gateway import DEFAULT_ROUTING
from upmovies.billing.gateway import BillingConfigurationError
from upmovies.config import get_settings
from upmovies.ingest.models import IngestRun
from upmovies.llm import StageConfigurationError
from upmovies.mail import MailConfigurationError, MailGateway
from upmovies.main import app, lifespan, run_startup_cleanup


async def test_startup_cleanup_cancels_stale_running_runs(session):
    stale = IngestRun(
        kind="tmdb",
        status="running",
        started_at=datetime.now(UTC) - timedelta(minutes=60),
    )
    fresh = IngestRun(kind="feeds", status="running", started_at=datetime.now(UTC))
    session.add_all([stale, fresh])
    await session.commit()

    cancelled = await run_startup_cleanup(session, stale_after_minutes=15)
    await session.commit()

    assert cancelled == 1
    rows = {
        r.kind: r.status
        for r in (
            await session.execute(select(IngestRun), execution_options={"populate_existing": True})
        ).scalars()
    }
    assert rows["tmdb"] == "cancelled"
    assert rows["feeds"] == "running"


# --- LLM routing validation at startup (NEU-981, spec §7) -----------------------


async def test_lifespan_validates_the_llm_routing_and_still_starts(session, monkeypatch):
    """The default deploy boots exactly as before, cleanup and all — the check is a guard on
    the way in, not a new reason for a healthy container to fail."""
    settings = get_settings().model_copy(update=DEFAULT_ROUTING)
    monkeypatch.setattr("upmovies.main.get_settings", lambda: settings)
    stale = IngestRun(
        kind="tmdb", status="running", started_at=datetime.now(UTC) - timedelta(minutes=60)
    )
    session.add(stale)
    await session.commit()

    async with lifespan(app):
        pass

    status = (
        await session.execute(
            select(IngestRun.status).where(IngestRun.id == stale.id),
            execution_options={"populate_existing": True},
        )
    ).scalar_one()
    assert status == "cancelled"


async def test_lifespan_refuses_to_start_a_stage_it_cannot_price(monkeypatch):
    """`CLUSTER_PROVIDER` moved, `CLUSTER_MODEL` left behind. Without this the container
    starts, the nightly link run reaches its clustering stage, and `rates_for` raises a bare
    `KeyError` after the run has already committed a few hundred link rows."""
    settings = get_settings().model_copy(
        update={
            **DEFAULT_ROUTING,
            "cluster_provider": "deepinfra",
            "deepinfra_api_key": SecretStr("di-x"),
        }
    )
    monkeypatch.setattr("upmovies.main.get_settings", lambda: settings)
    with pytest.raises(StageConfigurationError, match="cluster"):
        async with lifespan(app):
            pass


async def test_lifespan_refuses_to_start_a_stage_with_no_credential(monkeypatch):
    """The optional credentials' safety net (design §8): unset is fine until a stage points
    at that provider, and then it fails here rather than mid-run."""
    settings = get_settings().model_copy(
        update={
            **DEFAULT_ROUTING,
            "summary_provider": "deepseek",
            "summary_model": "deepseek-v4-flash",
            "deepseek_api_key": None,
        }
    )
    monkeypatch.setattr("upmovies.main.get_settings", lambda: settings)
    with pytest.raises(StageConfigurationError, match="DEEPSEEK_API_KEY"):
        async with lifespan(app):
            pass


@pytest.mark.parametrize("effort", [None, "low"])
async def test_lifespan_starts_with_a_stage_on_a_current_claude_model(monkeypatch, effort):
    """NEU-3011: `claude-haiku-5-5` is priced and known to the adapter, with or without an
    effort, so a stage routed to it boots."""
    settings = get_settings().model_copy(
        update={**DEFAULT_ROUTING, "link_model": "claude-haiku-5-5", "link_effort": effort}
    )
    monkeypatch.setattr("upmovies.main.get_settings", lambda: settings)
    async with lifespan(app):
        pass


async def test_lifespan_refuses_an_effort_the_stages_model_does_not_accept(monkeypatch):
    """`claude-haiku-4-5` answers any `effort` with a 400: refused at boot, not mid-run."""
    settings = get_settings().model_copy(update={**DEFAULT_ROUTING, "summary_effort": "low"})
    monkeypatch.setattr("upmovies.main.get_settings", lambda: settings)
    with pytest.raises(StageConfigurationError, match="summarize"):
        async with lifespan(app):
            pass


# --- mail configuration validation at startup (NEU-1338, D-30) -----------------

# What a deploy that has turned mail on looks like. Applied with `Settings.model_copy` rather
# than read from the container's env, for the same reason `DEFAULT_ROUTING` is: a locally set
# MAIL_PROVIDER must not decide whether a happy-path test passes.
RESEND_MAIL: dict[str, object] = {
    "mail_provider": "resend",
    "mail_from": "Backlotter <no-reply@upmovies.test>",
    "resend_api_key": SecretStr("re_test"),
    "api_base_url": "https://api.upmovies.test",
}
NOOP_MAIL: dict[str, object] = {
    "mail_provider": "noop",
    "mail_from": "",
    "resend_api_key": None,
}


async def test_lifespan_puts_a_mailer_on_app_state_for_the_routes_to_depend_on(monkeypatch):
    """`MailGateway` is injectable because the lifespan is what owns its connection pool —
    one per process, closed on shutdown, reached from a request through `deps.get_mailer`."""
    settings = get_settings().model_copy(update={**DEFAULT_ROUTING, **NOOP_MAIL})
    monkeypatch.setattr("upmovies.main.get_settings", lambda: settings)

    async with lifespan(app):
        assert isinstance(app.state.mailer, MailGateway)
        assert app.state.mailer.provider == "noop"


async def test_lifespan_refuses_to_start_with_a_mail_provider_it_has_no_key_for(monkeypatch):
    """Without this the container starts, a user signs up, their row commits, and the
    verification mail they are now waiting for fails — the one state the account flow cannot
    retry out of."""
    settings = get_settings().model_copy(
        update={**DEFAULT_ROUTING, **RESEND_MAIL, "resend_api_key": None}
    )
    monkeypatch.setattr("upmovies.main.get_settings", lambda: settings)

    with pytest.raises(MailConfigurationError, match="RESEND_API_KEY"):
        async with lifespan(app):
            pass


async def test_lifespan_refuses_to_start_with_an_undeliverable_sender(monkeypatch):
    settings = get_settings().model_copy(
        update={**DEFAULT_ROUTING, **RESEND_MAIL, "mail_from": "Backlotter"}
    )
    monkeypatch.setattr("upmovies.main.get_settings", lambda: settings)

    with pytest.raises(MailConfigurationError, match="MAIL_FROM"):
        async with lifespan(app):
            pass


async def test_lifespan_clears_the_mailer_on_shutdown(monkeypatch):
    """`app` is a module-level singleton, so a closed gateway left on its state outlives the
    lifespan that owned it — and the next caller would get `RuntimeError: ... is closed`
    instead of the `mail_unavailable` 500 that says what to do about it."""
    settings = get_settings().model_copy(update={**DEFAULT_ROUTING, **NOOP_MAIL})
    monkeypatch.setattr("upmovies.main.get_settings", lambda: settings)

    async with lifespan(app):
        pass

    assert app.state.mailer is None


async def test_lifespan_refuses_to_sell_with_a_stripe_setting_missing(monkeypatch):
    """SB-16: left to the first buyer, a missing price or key is a checkout that fails after
    they decided to pay."""
    settings = get_settings().model_copy(
        update={**DEFAULT_ROUTING, **NOOP_MAIL, "billing_enabled": True, "stripe_secret_key": None}
    )
    monkeypatch.setattr("upmovies.main.get_settings", lambda: settings)

    with pytest.raises(BillingConfigurationError, match="STRIPE_SECRET_KEY"):
        async with lifespan(app):
            pass


@pytest.mark.parametrize("key", [None, "", "stripe-key-under-test"])
async def test_lifespan_opens_the_stripe_gateway_when_there_is_a_key(monkeypatch, key):
    """With billing off: the webhook works while selling is off, and a deployment with no key
    has no gateway."""
    settings = get_settings().model_copy(
        update={
            **DEFAULT_ROUTING,
            **NOOP_MAIL,
            "billing_enabled": False,
            "stripe_secret_key": SecretStr(key) if key is not None else None,
        }
    )
    monkeypatch.setattr("upmovies.main.get_settings", lambda: settings)

    async with lifespan(app):
        assert (app.state.stripe is not None) == bool(key)

    assert app.state.stripe is None
