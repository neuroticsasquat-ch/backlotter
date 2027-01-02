import functools
import re
from pathlib import Path
from typing import get_args

import pytest
from pydantic import SecretStr, ValidationError

from upmovies.config import Effort, MailProvider, Provider, Settings, secret_value
from upmovies.link.resolve.scoring import ACCEPT_FLOOR, ACCEPT_MARGIN
from upmovies.link.retrieval import (
    DEFAULT_CANDIDATE_LIMIT,
    DEFAULT_SCORE_THRESHOLD,
    MAX_ZERO_CANDIDATE_RATE,
    MIN_MEAN_CANDIDATES,
    MIN_STORIES_FOR_BREACH,
    SATURATION_WARN_RATE,
)
from upmovies.link.rule_health import AUDIT_HARD, AUDIT_MIN_AUDITED, AUDIT_RATE, AUDIT_SOFT
from upmovies.llm.gateway import validate_stage_configuration
from upmovies.llm.registry import PROVIDERS
from upmovies.llm.types import Effort as LLMEffort
from upmovies.mail.registry import MAIL_PROVIDERS

_REQUIRED_ENV = {
    "DATABASE_URL": "postgresql+asyncpg://a:b@c:5432/d",
    "ADMIN_TOKEN": "xxx",
    "TMDB_BASE_URL": "http://tmdb-proxy:8000/3",
    "ANTHROPIC_API_KEY": "anthropic-xxx",
}


def _set_required(monkeypatch):
    for key, value in _REQUIRED_ENV.items():
        monkeypatch.setenv(key, value)


def test_settings_reads_tmdb_base_url_from_env(monkeypatch):
    _set_required(monkeypatch)
    s = Settings()  # type: ignore[call-arg]
    assert s.tmdb_base_url == "http://tmdb-proxy:8000/3"


def test_settings_has_sensible_tmdb_defaults(monkeypatch):
    _set_required(monkeypatch)
    monkeypatch.delenv("TMDB_RETRY_MAX_ATTEMPTS", raising=False)
    s = Settings()  # type: ignore[call-arg]
    assert s.tmdb_retry_max_attempts == 5


def test_settings_has_sensible_ingestion_defaults(monkeypatch):
    _set_required(monkeypatch)
    for key in (
        "TMDB_RELEASE_WINDOW_PAST_DAYS",
        "TMDB_RELEASE_WINDOW_FUTURE_DAYS",
        "TMDB_MIN_POPULARITY",
        "TMDB_EXCLUDED_STATUSES",
        "INGEST_CONSECUTIVE_FAILURE_THRESHOLD",
        "INGEST_STALE_RUN_MINUTES",
    ):
        monkeypatch.delenv(key, raising=False)
    s = Settings()  # type: ignore[call-arg]
    assert s.tmdb_release_window_past_days == 0
    assert s.tmdb_release_window_future_days == 1095
    assert s.tmdb_min_popularity == 1.0
    assert s.tmdb_excluded_statuses == frozenset({"Released", "Canceled"})
    assert s.ingest_consecutive_failure_threshold == 10
    assert s.ingest_stale_run_minutes == 30


def test_settings_excluded_statuses_parsed_and_overridable(monkeypatch):
    _set_required(monkeypatch)
    monkeypatch.setenv("TMDB_EXCLUDED_STATUSES", "Released, Canceled , Rumored")
    s = Settings()  # type: ignore[call-arg]
    assert s.tmdb_excluded_statuses == frozenset({"Released", "Canceled", "Rumored"})


def test_settings_ingestion_overrides_from_env(monkeypatch):
    _set_required(monkeypatch)
    monkeypatch.setenv("TMDB_MIN_POPULARITY", "2.5")
    monkeypatch.setenv("TMDB_RELEASE_WINDOW_FUTURE_DAYS", "365")
    s = Settings()  # type: ignore[call-arg]
    assert s.tmdb_min_popularity == 2.5
    assert s.tmdb_release_window_future_days == 365


def test_settings_link_batch_size_default(monkeypatch):
    """20, re-derived at NEU-1001 — the reply ceiling sets it now, not a cached prefix."""
    _set_required(monkeypatch)
    monkeypatch.delenv("LINK_BATCH_SIZE", raising=False)
    s = Settings()  # type: ignore[call-arg]
    assert s.link_batch_size == 20


def test_settings_link_batch_size_override_from_env(monkeypatch):
    _set_required(monkeypatch)
    monkeypatch.setenv("LINK_BATCH_SIZE", "10")
    s = Settings()  # type: ignore[call-arg]
    assert s.link_batch_size == 10


def test_settings_summary_defaults(monkeypatch):
    _set_required(monkeypatch)
    for key in ("SUMMARY_MODEL", "SUMMARY_PROMPT_VERSION"):
        monkeypatch.delenv(key, raising=False)
    s = Settings()  # type: ignore[call-arg]
    assert s.summary_model == "claude-haiku-4-5"
    assert s.summary_prompt_version == "9"


def test_settings_summary_overrides_from_env(monkeypatch):
    _set_required(monkeypatch)
    monkeypatch.setenv("SUMMARY_MODEL", "claude-sonnet-4-6")
    monkeypatch.setenv("SUMMARY_PROMPT_VERSION", "2")
    s = Settings()  # type: ignore[call-arg]
    assert s.summary_model == "claude-sonnet-4-6"
    assert s.summary_prompt_version == "2"


_PROVIDER_ENV = (
    "LINK_PROVIDER",
    "CLUSTER_PROVIDER",
    "SUMMARY_PROVIDER",
    "DEEPINFRA_API_KEY",
    "DEEPSEEK_API_KEY",
)


def _clear_providers(monkeypatch):
    for key in _PROVIDER_ENV:
        monkeypatch.delenv(key, raising=False)


def test_settings_defaults_every_stage_to_anthropic(monkeypatch):
    """Default config must reproduce today's behaviour exactly — the gateway's exit criterion
    is capability, and nothing migrates (design §1)."""
    _set_required(monkeypatch)
    _clear_providers(monkeypatch)
    s = Settings()  # type: ignore[call-arg]
    assert s.link_provider == "anthropic"
    assert s.cluster_provider == "anthropic"
    assert s.summary_provider == "anthropic"


def test_settings_reads_per_stage_providers_from_env(monkeypatch):
    _set_required(monkeypatch)
    _clear_providers(monkeypatch)
    monkeypatch.setenv("CLUSTER_PROVIDER", "deepinfra")
    monkeypatch.setenv("SUMMARY_PROVIDER", "deepseek")
    s = Settings()  # type: ignore[call-arg]
    assert s.cluster_provider == "deepinfra"
    assert s.summary_provider == "deepseek"
    assert s.link_provider == "anthropic"  # untouched stages stay put


@pytest.mark.parametrize("key", ["LINK_PROVIDER", "CLUSTER_PROVIDER", "SUMMARY_PROVIDER"])
def test_settings_rejects_an_unknown_provider(monkeypatch, key):
    """What the `Literal` buys: a typo fails the container at boot rather than the stage at
    its first call, halfway through a nightly publish."""
    _set_required(monkeypatch)
    _clear_providers(monkeypatch)
    monkeypatch.setenv(key, "anthropik")
    with pytest.raises(ValidationError):
        Settings()  # type: ignore[call-arg]


def test_provider_literal_matches_the_registry():
    """`Provider` restates `llm.registry.PROVIDERS` because `config` cannot import the `llm`
    package — `llm.gateway` reads `Settings`, so the import would be circular. Same bind as
    the retrieval constants, same pinning test."""
    assert set(get_args(Provider)) == set(PROVIDERS)


_EFFORT_ENV = ("LINK_EFFORT", "CLUSTER_EFFORT", "SUMMARY_EFFORT", "RESOLVE_EFFORT")


def test_every_stage_effort_is_unset_by_default(monkeypatch):
    _set_required(monkeypatch)
    for key in _EFFORT_ENV:
        monkeypatch.delenv(key, raising=False)
    s = Settings()  # type: ignore[call-arg]
    assert (s.link_effort, s.cluster_effort, s.summary_effort, s.resolve_effort) == (None,) * 4


@pytest.mark.parametrize("key", _EFFORT_ENV)
def test_an_empty_effort_is_unset(monkeypatch, key):
    """The compose files pass `"${LINK_EFFORT:-}"`, so an effort nobody set arrives as ""."""
    _set_required(monkeypatch)
    monkeypatch.setenv(key, "")
    s = Settings()  # type: ignore[call-arg]
    assert getattr(s, key.lower().removesuffix("_effort") + "_effort") is None


def test_settings_reads_a_stage_effort_from_env(monkeypatch):
    _set_required(monkeypatch)
    monkeypatch.setenv("LINK_EFFORT", "low")
    assert Settings().link_effort == "low"  # type: ignore[call-arg]


def test_an_unknown_effort_fails_the_container_at_boot(monkeypatch):
    _set_required(monkeypatch)
    monkeypatch.setenv("LINK_EFFORT", "extreme")
    with pytest.raises(ValidationError):
        Settings()  # type: ignore[call-arg]


def test_effort_literal_matches_the_llm_one():
    """`config` restates `llm.types.Effort` for the `Provider` reason: it cannot import `llm`."""
    assert set(get_args(Effort)) == set(get_args(LLMEffort))


def test_mail_provider_literal_matches_the_mail_registry():
    """Same bind, same reason, same pinning test: `mail.gateway` reads `Settings`, so `config`
    restates the provider names rather than importing the `mail` package."""
    assert set(get_args(MailProvider)) == set(MAIL_PROVIDERS)


def test_mail_defaults_keep_todays_deploys_booting(monkeypatch):
    """No deploy has a Resend account yet. Defaulting `MAIL_PROVIDER` to `resend` would fail
    every one of their boots the moment the mail gateway merges."""
    _set_required(monkeypatch)
    for key in ("MAIL_PROVIDER", "MAIL_FROM", "RESEND_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    s = Settings()  # type: ignore[call-arg]
    assert s.mail_provider == "noop"
    assert s.mail_from == ""
    assert s.resend_api_key is None


def test_settings_reads_the_mail_configuration_from_env(monkeypatch):
    _set_required(monkeypatch)
    monkeypatch.setenv("MAIL_PROVIDER", "resend")
    monkeypatch.setenv("MAIL_FROM", "Backlotter <no-reply@example.com>")
    monkeypatch.setenv("RESEND_API_KEY", "re_x")
    s = Settings()  # type: ignore[call-arg]
    assert s.mail_provider == "resend"
    assert s.mail_from == "Backlotter <no-reply@example.com>"
    assert s.resend_api_key == SecretStr("re_x")


def test_billing_is_off_and_unconfigured_by_default(monkeypatch):
    """SB-16: every deployment runs without a Stripe account until launch."""
    _set_required(monkeypatch)
    for key in (
        "BILLING_ENABLED",
        "STRIPE_SECRET_KEY",
        "STRIPE_WEBHOOK_SECRET",
        "STRIPE_PRICE_MONTHLY",
        "STRIPE_PRICE_ANNUAL",
        "BILLING_GRACE_DAYS",
    ):
        monkeypatch.delenv(key, raising=False)
    s = Settings()  # type: ignore[call-arg]
    assert s.billing_enabled is False
    assert (s.stripe_secret_key, s.stripe_webhook_secret) == (None, None)
    assert (s.stripe_price_monthly, s.stripe_price_annual) == ("", "")
    assert s.billing_grace_days == 7


def test_settings_reads_the_billing_configuration_from_env(monkeypatch):
    _set_required(monkeypatch)
    monkeypatch.setenv("BILLING_ENABLED", "true")
    monkeypatch.setenv("STRIPE_SECRET_KEY", "key")
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "hook")
    monkeypatch.setenv("STRIPE_PRICE_MONTHLY", "price_m")
    monkeypatch.setenv("STRIPE_PRICE_ANNUAL", "price_a")
    monkeypatch.setenv("BILLING_GRACE_DAYS", "3")
    s = Settings()  # type: ignore[call-arg]
    assert s.billing_enabled is True
    assert s.stripe_secret_key == SecretStr("key")
    assert s.stripe_webhook_secret == SecretStr("hook")
    assert (s.stripe_price_monthly, s.stripe_price_annual) == ("price_m", "price_a")
    assert s.billing_grace_days == 3


def test_an_unknown_mail_provider_fails_the_container_at_boot(monkeypatch):
    _set_required(monkeypatch)
    monkeypatch.setenv("MAIL_PROVIDER", "postmark")
    with pytest.raises(ValidationError):
        Settings()  # type: ignore[call-arg]


def test_the_slate_weekday_defaults_to_thursday_and_reads_from_env(monkeypatch):
    """DC-2: the product's slate day is Thursday unless Coolify says otherwise."""
    _set_required(monkeypatch)
    monkeypatch.delenv("SLATE_WEEKDAY", raising=False)
    assert Settings().slate_weekday == "thursday"  # type: ignore[call-arg]
    monkeypatch.setenv("SLATE_WEEKDAY", "monday")
    assert Settings().slate_weekday == "monday"  # type: ignore[call-arg]


def test_an_unknown_slate_weekday_fails_the_container_at_boot(monkeypatch):
    """A misspelled day must not boot into a daily slot that never carries the slate."""
    _set_required(monkeypatch)
    monkeypatch.setenv("SLATE_WEEKDAY", "Thursday")
    with pytest.raises(ValidationError):
        Settings()  # type: ignore[call-arg]


def test_weekdays_are_in_date_weekday_order():
    """`carries_slate` indexes `WEEKDAYS` by `date.weekday()`; 2026-09-21 is a Monday."""
    from datetime import date, timedelta

    from upmovies.config import WEEKDAYS

    for n, name in enumerate(WEEKDAYS):
        assert f"{date(2026, 9, 21) + timedelta(days=n):%A}".lower() == name


def test_settings_provider_credentials_are_optional(monkeypatch):
    """Adding these as required fields would break every deploy that does not use them
    (design §8) — which today is all of them."""
    _set_required(monkeypatch)
    _clear_providers(monkeypatch)
    s = Settings()  # type: ignore[call-arg]
    assert s.deepinfra_api_key is None
    assert s.deepseek_api_key is None


def test_settings_reads_provider_credentials_from_env(monkeypatch):
    _set_required(monkeypatch)
    _clear_providers(monkeypatch)
    monkeypatch.setenv("DEEPINFRA_API_KEY", "di-xxx")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "ds-xxx")
    s = Settings()  # type: ignore[call-arg]
    assert s.deepinfra_api_key == SecretStr("di-xxx")
    assert s.deepseek_api_key == SecretStr("ds-xxx")


@pytest.mark.parametrize("value", [None, ""])
def test_settings_requires_a_tmdb_base_url(monkeypatch, value: str | None):
    """No default, and not empty either: the prod compose file passes `${TMDB_BASE_URL}`, which
    a resource with no Coolify value fills with the empty string (NEU-2701)."""
    _set_required(monkeypatch)
    if value is None:
        monkeypatch.delenv("TMDB_BASE_URL", raising=False)
    else:
        monkeypatch.setenv("TMDB_BASE_URL", value)
    with pytest.raises(ValidationError):
        Settings()  # type: ignore[call-arg]


def test_settings_public_base_url_default(monkeypatch):
    _set_required(monkeypatch)
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    s = Settings()  # type: ignore[call-arg]
    assert s.public_base_url == "http://localhost:5173"


def test_settings_public_base_url_override_from_env(monkeypatch):
    _set_required(monkeypatch)
    monkeypatch.setenv("PUBLIC_BASE_URL", "https://backlotter.com")
    s = Settings()  # type: ignore[call-arg]
    assert s.public_base_url == "https://backlotter.com"


def test_settings_min_runtime_default(monkeypatch):
    _set_required(monkeypatch)
    monkeypatch.delenv("TMDB_MIN_RUNTIME", raising=False)
    s = Settings()  # type: ignore[call-arg]
    assert s.tmdb_min_runtime == 60


def test_settings_min_runtime_override_from_env(monkeypatch):
    _set_required(monkeypatch)
    monkeypatch.setenv("TMDB_MIN_RUNTIME", "0")
    s = Settings()  # type: ignore[call-arg]
    assert s.tmdb_min_runtime == 0


def test_settings_link_singular_dedup_days_default(monkeypatch):
    _set_required(monkeypatch)
    monkeypatch.delenv("LINK_SINGULAR_DEDUP_DAYS", raising=False)
    s = Settings()  # type: ignore[call-arg]
    assert s.link_singular_dedup_days == 14


def test_settings_link_singular_dedup_days_override_from_env(monkeypatch):
    _set_required(monkeypatch)
    monkeypatch.setenv("LINK_SINGULAR_DEDUP_DAYS", "7")
    s = Settings()  # type: ignore[call-arg]
    assert s.link_singular_dedup_days == 7


def test_settings_link_release_change_window_days_default(monkeypatch):
    _set_required(monkeypatch)
    monkeypatch.delenv("LINK_RELEASE_CHANGE_WINDOW_DAYS", raising=False)
    s = Settings()  # type: ignore[call-arg]
    assert s.link_release_change_window_days == 14


def test_settings_link_release_change_window_days_override_from_env(monkeypatch):
    _set_required(monkeypatch)
    monkeypatch.setenv("LINK_RELEASE_CHANGE_WINDOW_DAYS", "3")
    s = Settings()  # type: ignore[call-arg]
    assert s.link_release_change_window_days == 3


_RETRIEVAL_ENV = (
    "LINK_RETRIEVAL_THRESHOLD",
    "LINK_RETRIEVAL_MAX_CANDIDATES",
    "LINK_RETRIEVAL_MAX_ZERO_CANDIDATE_RATE",
    "LINK_RETRIEVAL_MIN_MEAN_CANDIDATES",
    "LINK_RETRIEVAL_HEALTH_MIN_STORIES",
    "LINK_RETRIEVAL_SATURATION_WARN_RATE",
    "LINK_RULE_REJECT_MODE",
)


def _clear_retrieval(monkeypatch):
    for key in _RETRIEVAL_ENV:
        monkeypatch.delenv(key, raising=False)


def test_settings_link_retrieval_tuning_defaults(monkeypatch):
    """Both settings default, so no local or test run needs new env (NEU-995)."""
    _set_required(monkeypatch)
    _clear_retrieval(monkeypatch)
    s = Settings()  # type: ignore[call-arg]
    # T=0.5 was re-derived at NEU-2742 and is held because every T above it drops the picks
    # scoring the 0.5 floor. K=47 is NEU-2779's: with placeholder titles first among tied
    # scores, the deepest pick in any window is at rank 43, plus the named margin of 4.
    assert s.link_retrieval_threshold == 0.5
    assert s.link_retrieval_max_candidates == 47


def test_settings_link_retrieval_defaults_match_the_selector(monkeypatch):
    """The tuning defaults must not drift from `link.retrieval.select`'s own.

    They are duplicated rather than shared because `config` cannot import the selector:
    `retrieval/index.py` reads settings, so the import would be circular. This pins them.
    """
    _set_required(monkeypatch)
    _clear_retrieval(monkeypatch)
    s = Settings()  # type: ignore[call-arg]
    assert s.link_retrieval_threshold == DEFAULT_SCORE_THRESHOLD
    assert s.link_retrieval_max_candidates == DEFAULT_CANDIDATE_LIMIT


_RESOLVE_ENV = (
    "RESOLVE_ACCEPT_FLOOR",
    "RESOLVE_ACCEPT_MARGIN",
    "RESOLVE_MENTIONS_PER_RUN",
    "RESOLVE_ENABLED",
)


def _clear_resolve(monkeypatch):
    for key in _RESOLVE_ENV:
        monkeypatch.delenv(key, raising=False)


def test_settings_resolve_defaults_match_the_scorer(monkeypatch):
    """The two thresholds must not drift from `link.resolve.scoring`'s own, which carry the
    derivation. Same duplication and same pinning as the retrieval pair above."""
    _set_required(monkeypatch)
    _clear_resolve(monkeypatch)
    s = Settings()  # type: ignore[call-arg]
    assert s.resolve_accept_floor == ACCEPT_FLOOR
    assert s.resolve_accept_margin == ACCEPT_MARGIN
    assert s.resolve_mentions_per_run == 500
    assert s.resolve_enabled is True


def test_settings_resolve_thresholds_move_from_env(monkeypatch):
    """The band widens by config, not by deploy — M4 ships before there is a corpus of
    resolved mentions to tune it against."""
    _set_required(monkeypatch)
    monkeypatch.setenv("RESOLVE_ACCEPT_FLOOR", "0.62")
    monkeypatch.setenv("RESOLVE_ACCEPT_MARGIN", "0.2")
    monkeypatch.setenv("RESOLVE_ENABLED", "false")
    s = Settings()  # type: ignore[call-arg]
    assert (s.resolve_accept_floor, s.resolve_accept_margin) == (0.62, 0.2)
    assert s.resolve_enabled is False


@pytest.mark.parametrize("floor", ["-0.1", "1.5"])
def test_settings_resolve_accept_floor_rejects_out_of_range(monkeypatch, floor):
    """Scores are bounded 0..1 by construction, so a floor outside that range can only mean a
    mistake — above 1.0 nothing ever accepts and every mention becomes an unlinked queue
    entry."""
    _set_required(monkeypatch)
    monkeypatch.setenv("RESOLVE_ACCEPT_FLOOR", floor)
    with pytest.raises(ValidationError):
        Settings()  # type: ignore[call-arg]


def test_settings_link_retrieval_tuning_overrides_from_env(monkeypatch):
    """T and K move by config, not by deploy — which is what made NEU-1001 a config change,
    and what lets the next catalog expansion be answered the same way."""
    _set_required(monkeypatch)
    monkeypatch.setenv("LINK_RETRIEVAL_THRESHOLD", "0.34")
    monkeypatch.setenv("LINK_RETRIEVAL_MAX_CANDIDATES", "10")
    s = Settings()  # type: ignore[call-arg]
    assert s.link_retrieval_threshold == 0.34
    assert s.link_retrieval_max_candidates == 10


@pytest.mark.parametrize("threshold", ["-0.1", "1.5"])
def test_settings_link_retrieval_threshold_rejects_out_of_range(monkeypatch, threshold):
    """Scores are token fractions, so a threshold outside 0..1 can only mean a mistake —
    above 1.0 nothing ever clears it and every story becomes a zero-candidate reject."""
    _set_required(monkeypatch)
    monkeypatch.setenv("LINK_RETRIEVAL_THRESHOLD", threshold)
    with pytest.raises(ValidationError):
        Settings()  # type: ignore[call-arg]


def test_settings_link_retrieval_max_candidates_rejects_zero(monkeypatch):
    """A cap of zero offers the model nothing while retrieval still reports a hit —
    a story that is neither linked nor a zero-candidate reject."""
    _set_required(monkeypatch)
    monkeypatch.setenv("LINK_RETRIEVAL_MAX_CANDIDATES", "0")
    with pytest.raises(ValidationError):
        Settings()  # type: ignore[call-arg]


def test_settings_retrieval_health_guard_defaults_match_the_rule(monkeypatch):
    """The hard-breach constants, duplicated into config for the same reason T and K are —
    `config` cannot import `link.retrieval` without a cycle — and pinned here (NEU-1002)."""
    _set_required(monkeypatch)
    _clear_retrieval(monkeypatch)
    s = Settings()  # type: ignore[call-arg]
    assert s.link_retrieval_max_zero_candidate_rate == MAX_ZERO_CANDIDATE_RATE
    assert s.link_retrieval_min_mean_candidates == MIN_MEAN_CANDIDATES
    assert s.link_retrieval_health_min_stories == MIN_STORIES_FOR_BREACH
    assert s.link_retrieval_saturation_warn_rate == SATURATION_WARN_RATE


def test_settings_retrieval_health_guard_overrides_from_env(monkeypatch):
    """A guard that can only be retuned by a deploy is one that gets switched off instead —
    and 1.0 is how it *is* switched off, no rate being above it."""
    _set_required(monkeypatch)
    monkeypatch.setenv("LINK_RETRIEVAL_MAX_ZERO_CANDIDATE_RATE", "1.0")
    monkeypatch.setenv("LINK_RETRIEVAL_MIN_MEAN_CANDIDATES", "0")
    monkeypatch.setenv("LINK_RETRIEVAL_HEALTH_MIN_STORIES", "200")
    s = Settings()  # type: ignore[call-arg]
    assert s.link_retrieval_max_zero_candidate_rate == 1.0
    # 0 is how the mean floor is switched off, no mean being below it (NEU-2780).
    assert s.link_retrieval_min_mean_candidates == 0.0
    assert s.link_retrieval_health_min_stories == 200


@pytest.mark.parametrize("rate", ["-0.1", "1.5"])
def test_settings_retrieval_max_zero_candidate_rate_rejects_out_of_range(monkeypatch, rate):
    """It is a share of the run's stories, so anything outside 0..1 can only be a mistake —
    and above 1.0 the guard is unreachable rather than merely lenient."""
    _set_required(monkeypatch)
    monkeypatch.setenv("LINK_RETRIEVAL_MAX_ZERO_CANDIDATE_RATE", rate)
    with pytest.raises(ValidationError):
        Settings()  # type: ignore[call-arg]


def test_settings_retrieval_min_mean_candidates_rejects_negative(monkeypatch):
    """A mean set size, so below 0 it is a mistake; 0 itself is the off switch."""
    _set_required(monkeypatch)
    monkeypatch.setenv("LINK_RETRIEVAL_MIN_MEAN_CANDIDATES", "-1")
    with pytest.raises(ValidationError):
        Settings()  # type: ignore[call-arg]


def test_settings_retrieval_health_min_stories_rejects_negative(monkeypatch):
    _set_required(monkeypatch)
    monkeypatch.setenv("LINK_RETRIEVAL_HEALTH_MIN_STORIES", "-1")
    with pytest.raises(ValidationError):
        Settings()  # type: ignore[call-arg]


def test_settings_sweep_admission_is_off_by_default(monkeypatch):
    """A sweep that admits nothing is the shipped configuration (spec §7.4): the master
    switch and all three tranches are off until a ramp ticket opens one."""
    _set_required(monkeypatch)
    s = Settings()  # type: ignore[call-arg]
    assert s.sweep_enabled is False
    assert (s.sweep_admit_directors, s.sweep_admit_writers, s.sweep_admit_cast) == (
        False,
        False,
        False,
    )


def test_settings_reads_sweep_admission_flags_from_env(monkeypatch):
    """Opening a tranche is an env change, not a deploy — which is what makes the ramp
    reversible in one move."""
    _set_required(monkeypatch)
    monkeypatch.setenv("SWEEP_ENABLED", "true")
    monkeypatch.setenv("SWEEP_ADMIT_DIRECTORS", "true")
    s = Settings()  # type: ignore[call-arg]
    assert s.sweep_enabled is True
    assert s.sweep_admit_directors is True
    assert (s.sweep_admit_writers, s.sweep_admit_cast) == (False, False)


def test_settings_retrieval_saturation_warn_rate_overrides_from_env(monkeypatch):
    """The soft tier is retunable from env for the same reason the hard one is, and 1.0 is
    how it is switched off — no rate being above it. Expected to be exercised: the threshold
    is provisional, calibrated on one post-flip run plus one offline grid (NEU-1088 §3.6)."""
    _set_required(monkeypatch)
    monkeypatch.setenv("LINK_RETRIEVAL_SATURATION_WARN_RATE", "0.2")
    s = Settings()  # type: ignore[call-arg]
    assert s.link_retrieval_saturation_warn_rate == 0.2


@pytest.mark.parametrize("rate", ["-0.1", "1.5"])
def test_settings_retrieval_saturation_warn_rate_rejects_out_of_range(monkeypatch, rate):
    """A share of the run's stories, same as the zero-candidate ceiling beside it."""
    _set_required(monkeypatch)
    monkeypatch.setenv("LINK_RETRIEVAL_SATURATION_WARN_RATE", rate)
    with pytest.raises(ValidationError):
        Settings()  # type: ignore[call-arg]


def test_settings_rule_reject_mode_defaults_to_off(monkeypatch):
    """The rule runs nowhere until production asks for it (NEU-2952)."""
    _set_required(monkeypatch)
    monkeypatch.delenv("LINK_RULE_REJECT_MODE", raising=False)
    assert Settings().link_rule_reject_mode == "off"  # type: ignore[call-arg]


@pytest.mark.parametrize("mode", ["off", "shadow", "on"])
def test_settings_rule_reject_mode_accepts_each_mode(monkeypatch, mode):
    """`on` is accepted before the cutover lands, so the flip is an env change, not a deploy."""
    _set_required(monkeypatch)
    monkeypatch.setenv("LINK_RULE_REJECT_MODE", mode)
    assert Settings().link_rule_reject_mode == mode  # type: ignore[call-arg]


def test_settings_rule_reject_mode_rejects_an_unknown_mode(monkeypatch):
    _set_required(monkeypatch)
    monkeypatch.setenv("LINK_RULE_REJECT_MODE", "shadowed")
    with pytest.raises(ValidationError):
        Settings()  # type: ignore[call-arg]


_AUDIT_ENV = (
    "LINK_RULE_AUDIT_RATE",
    "LINK_RULE_AUDIT_SOFT",
    "LINK_RULE_AUDIT_HARD",
    "LINK_RULE_AUDIT_MIN",
)


def test_settings_rule_audit_defaults_match_rule_health(monkeypatch):
    """The audit settings' defaults must not drift from `link.rule_health`'s own (NEU-2957),
    which `run_link_ingest` falls back to when a caller passes none."""
    _set_required(monkeypatch)
    for key in _AUDIT_ENV:
        monkeypatch.delenv(key, raising=False)
    s = Settings()  # type: ignore[call-arg]
    assert (
        s.link_rule_audit_rate,
        s.link_rule_audit_soft,
        s.link_rule_audit_hard,
        s.link_rule_audit_min,
    ) == (AUDIT_RATE, AUDIT_SOFT, AUDIT_HARD, AUDIT_MIN_AUDITED)
    assert (AUDIT_RATE, AUDIT_SOFT, AUDIT_HARD, AUDIT_MIN_AUDITED) == (0.05, 0.97, 0.90, 50)


def test_settings_rule_audit_overrides_from_env(monkeypatch):
    _set_required(monkeypatch)
    monkeypatch.setenv("LINK_RULE_AUDIT_RATE", "1.0")
    monkeypatch.setenv("LINK_RULE_AUDIT_SOFT", "0.95")
    monkeypatch.setenv("LINK_RULE_AUDIT_HARD", "0")
    monkeypatch.setenv("LINK_RULE_AUDIT_MIN", "10")
    s = Settings()  # type: ignore[call-arg]
    assert (
        s.link_rule_audit_rate,
        s.link_rule_audit_soft,
        s.link_rule_audit_hard,
        s.link_rule_audit_min,
    ) == (1.0, 0.95, 0.0, 10)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("LINK_RULE_AUDIT_RATE", "1.5"),
        ("LINK_RULE_AUDIT_RATE", "-0.1"),
        ("LINK_RULE_AUDIT_SOFT", "1.1"),
        ("LINK_RULE_AUDIT_HARD", "-1"),
        ("LINK_RULE_AUDIT_MIN", "-1"),
    ],
)
def test_settings_rule_audit_rejects_out_of_range(monkeypatch, key, value):
    _set_required(monkeypatch)
    monkeypatch.setenv(key, value)
    with pytest.raises(ValidationError):
        Settings()  # type: ignore[call-arg]


# --- prod compose drift (NEU-1088) ---------------------------------------------------

_PROD_COMPOSE = Path(__file__).parents[2] / "docker-compose.prod.yml"

# Every retrieval setting `docker-compose.prod.yml` passes through, against the `Settings`
# field it feeds. Production reads its environment from that file, so a fallback left behind
# here does not merely disagree with the code — it *wins over* it, silently.
_PINNED_PROD_FALLBACKS = (
    ("LINK_RETRIEVAL_THRESHOLD", "link_retrieval_threshold"),
    ("LINK_RETRIEVAL_MAX_CANDIDATES", "link_retrieval_max_candidates"),
    ("LINK_RETRIEVAL_MAX_ZERO_CANDIDATE_RATE", "link_retrieval_max_zero_candidate_rate"),
    ("LINK_RETRIEVAL_MIN_MEAN_CANDIDATES", "link_retrieval_min_mean_candidates"),
    ("LINK_RETRIEVAL_HEALTH_MIN_STORIES", "link_retrieval_health_min_stories"),
    ("LINK_RETRIEVAL_SATURATION_WARN_RATE", "link_retrieval_saturation_warn_rate"),
    # The rule's reject side (NEU-2952). A fallback left at `shadow` would run the rule on a
    # fresh environment that never asked for it.
    ("LINK_RULE_REJECT_MODE", "link_rule_reject_mode"),
    # The audit sample (NEU-2957). A stale floor would arm or disarm the collapse detector
    # without anyone asking.
    ("LINK_RULE_AUDIT_RATE", "link_rule_audit_rate"),
    ("LINK_RULE_AUDIT_SOFT", "link_rule_audit_soft"),
    ("LINK_RULE_AUDIT_HARD", "link_rule_audit_hard"),
    ("LINK_RULE_AUDIT_MIN", "link_rule_audit_min"),
    # The arrangement (NEU-3047). A fallback left at `identity>cluster-news` would seed a fresh
    # environment with an arrangement that needs a service it may not have; the band, like the
    # audit floors, would arm or disarm the run's failure without anyone asking.
    ("LINK_ARRANGEMENT", "link_arrangement"),
    ("LINK_CLASSIFIER_REJECT_WARN_LOW", "link_classifier_reject_warn_low"),
    ("LINK_CLASSIFIER_REJECT_WARN_HIGH", "link_classifier_reject_warn_high"),
    ("LINK_CLASSIFIER_REJECT_MAX", "link_classifier_reject_max"),
    ("LINK_CLASSIFIER_HEALTH_MIN_STORIES", "link_classifier_health_min_stories"),
    # Not a tuning constant, but the same failure: the day the code default moves to `resend`,
    # a fallback left at `noop` is a production that goes on sending nothing while the deploy
    # reports success.
    ("MAIL_PROVIDER", "mail_provider"),
    # The rate-limit buckets (NEU-1344), for the same reason: a bucket is only as good as the
    # value production actually boots with, and a fallback left behind here wins over the code
    # silently. Only the string buckets are pinned — `RATE_LIMIT_ENABLED` and
    # `RATE_LIMIT_PUBLIC_ENABLED` are bools, and the comparison below reads the compose value
    # through the field's own type, where `bool("false")` is True.
    ("RATE_LIMIT_SIGNUP", "rate_limit_signup"),
    ("RATE_LIMIT_LOGIN", "rate_limit_login"),
    ("RATE_LIMIT_AUTH_REQUEST", "rate_limit_auth_request"),
    ("RATE_LIMIT_IMPORT", "rate_limit_import"),
    ("RATE_LIMIT_PUBLIC", "rate_limit_public"),
    ("RATE_LIMIT_ICS", "rate_limit_ics"),
    ("RATE_LIMIT_DIGEST_UNSUBSCRIBE", "rate_limit_digest_unsubscribe"),
    ("RATE_LIMIT_EXPORT", "rate_limit_export"),
    ("RATE_LIMIT_WAITLIST", "rate_limit_waitlist"),
    ("RATE_LIMIT_WAITLIST_REMOVE", "rate_limit_waitlist_remove"),
    ("RATE_LIMIT_CHECKOUT", "rate_limit_checkout"),
    # The watch-provider poll's age window (NEU-1374). Tuning constants in the §4.5 sense —
    # they set what the poll costs and how quickly a home release is noticed — so they fail the
    # same way a stale K does: silently, with a green deploy.
    ("PROVIDER_POLL_MIN_AGE_DAYS", "provider_poll_min_age_days"),
    ("PROVIDER_POLL_MAX_AGE_DAYS", "provider_poll_max_age_days"),
    # The slate day (NEU-1462). Not a tuning constant either, but a stale fallback would move
    # every daily reader's slate off the day the weekly slot is scheduled on, silently.
    ("SLATE_WEEKDAY", "slate_weekday"),
    # The credits-snapshot window (NEU-2651). A stale fallback would make a resumed sweep
    # reuse for longer or shorter than the code says, silently.
    ("SWEEP_ENUMERATE_REUSE_HOURS", "sweep_enumerate_reuse_hours"),
    # The images job's bucket and limits (NEU-3106). A stale fallback would point a fresh
    # environment at another bucket, or run the first fill at a rate or length nobody chose.
    ("IMAGES_BUCKET", "images_bucket"),
    ("IMAGES_RATE_PER_SECOND", "images_rate_per_second"),
    ("IMAGES_RUN_BUDGET_MINUTES", "images_run_budget_minutes"),
    # Its ages (NEU-3107): a stale fallback would renew at the wrong day, or let a file reach the
    # bucket's deletion without the run failing.
    ("IMAGES_RENEW_AFTER_DAYS", "images_renew_after_days"),
    ("IMAGES_MAX_RENEWALS_PER_RUN", "images_max_renewals_per_run"),
    ("IMAGES_MIN_COVERAGE", "images_min_coverage"),
    ("IMAGES_MAX_AGE_DAYS", "images_max_age_days"),
)


@functools.cache
def _prod_compose_text() -> str:
    """Read once per session: every pinned fallback and the stage-routing seeds come from it."""
    return _PROD_COMPOSE.read_text()


def _compose_fallback(env_name: str) -> str:
    """The `VALUE` out of a `NAME: "${NAME:-VALUE}"` line in the prod compose file.

    Read with a regex rather than a YAML parse: what is being checked is the *interpolation
    default* inside the string, which no YAML loader resolves — to a parser the value is
    opaquely `${NAME:-VALUE}`, so parsing would buy nothing and cost a dependency."""
    match = re.search(
        rf'^\s*{env_name}:\s*"\$\{{{env_name}:-(?P<value>[^}}]*)\}}"\s*$',
        _prod_compose_text(),
        re.MULTILINE,
    )
    assert match is not None, f"{env_name} is not passed through docker-compose.prod.yml"
    return match.group("value")


@pytest.mark.skipif(
    not _PROD_COMPOSE.exists(),
    reason=(
        "docker-compose.prod.yml is not visible from inside the dev container — CI runs "
        "pytest against the checkout, where it is, and is the enforcement point"
    ),
)
@pytest.mark.parametrize(("env_name", "field"), _PINNED_PROD_FALLBACKS)
def test_prod_compose_fallbacks_match_the_code_defaults(monkeypatch, env_name, field):
    """A stale fallback in `docker-compose.prod.yml` silently overrides a retune.

    This is not hypothetical. NEU-1088 moved K from 25 to 35 and the zero-candidate ceiling
    from 0.25 to 0.10, and production kept running the old pair — the compose file pinned
    `${LINK_RETRIEVAL_MAX_CANDIDATES:-25}`, so the new code default was dead on arrival and
    the deploy looked entirely successful. Nothing failed; the retune simply did not happen.

    **What this does not guarantee, and it is the more important half.** On Coolify a
    `${NAME:-default}` reference is a *seed*, not a runtime default: Coolify parses it the
    first time it sees the variable, stores a UI entry holding that value, and from then on
    the UI entry is what reaches the container. Editing the fallback afterwards changes
    nothing in production. So this test guards the value a **fresh** environment is seeded
    with — a genuinely new variable, a rebuilt app, or a bare
    `docker compose -f docker-compose.prod.yml up` — and it cannot see Coolify at all.

    NEU-1088 is the worked example: K moved 25 → 35 in the code *and* here, CI was green, the
    deploy succeeded, and production went on running 25 because a Coolify entry seeded months
    earlier was shadowing the file. **Retuning a constant is a code change and a Coolify env
    change.** See the deploy checklist in `.claude/CLAUDE.md`.

    **CI is the enforcement point, and deliberately the only one.** There pytest runs against
    the checkout and the file is simply present. Inside the dev container it is not: it was
    briefly bind-mounted, and a single-file bind mount tracks the *inode*, so every
    `git checkout` between branches replaced the file and left the mount dangling — the whole
    suite then failed on a missing path that was sitting right there on the host. A static
    consistency check between two files in the repo is not worth breaking the local loop on
    every branch switch, so it skips here and runs there."""
    _set_required(monkeypatch)
    _clear_retrieval(monkeypatch)
    settings = Settings()  # type: ignore[call-arg]
    expected = getattr(settings, field)
    # Compared as the *field's* type, not as text: "0.10" and "0.1" are the same threshold,
    # and a test that insisted on the spelling would fail on a harmless reformat.
    assert type(expected)(_compose_fallback(env_name)) == expected


# The stage routing `docker-compose.prod.yml` seeds. `docker-compose.worker.yml` is held equal
# to it by `tests/unit/test_worker_compose.py`, so checking the API's file checks both.
_STAGE_ROUTING_ENV = (
    "LINK_PROVIDER",
    "LINK_MODEL",
    "CLUSTER_PROVIDER",
    "CLUSTER_MODEL",
    "SUMMARY_PROVIDER",
    "SUMMARY_MODEL",
    "RESOLVE_PROVIDER",
    "RESOLVE_MODEL",
    "LINK_EFFORT",
    "CLUSTER_EFFORT",
    "SUMMARY_EFFORT",
    "RESOLVE_EFFORT",
)


@pytest.mark.skipif(
    not _PROD_COMPOSE.exists(),
    reason=(
        "docker-compose.prod.yml is not visible from inside the dev container — CI runs "
        "pytest against the checkout, where it is, and is the enforcement point"
    ),
)
def test_prod_compose_stage_routing_seeds_pass_boot_validation(monkeypatch):
    """The stage pairs a fresh environment is seeded with would boot (NEU-3013, D-3013.5).

    A mistyped model id, a pair with no pricing entry, or an effort the Anthropic model
    refuses would otherwise pass CI and fail the container on its first deploy from a fresh
    environment. Pins no particular pair, so a later routing change needs no edit here."""
    _set_required(monkeypatch)
    monkeypatch.setenv("DEEPINFRA_API_KEY", "deepinfra-xxx")
    for env_name in _STAGE_ROUTING_ENV:
        monkeypatch.setenv(env_name, _compose_fallback(env_name))
    validate_stage_configuration(Settings())  # type: ignore[call-arg]


def test_settings_has_sanity_hold_defaults(monkeypatch):
    """The shipped D-8 thresholds. They live in code rather than only in Coolify because a
    variable absent from the first deploy is one somebody has to add by hand."""
    _set_required(monkeypatch)
    settings = Settings()  # pyright: ignore[reportCallIssue]
    assert settings.sweep_sanity_max_films_per_day == 20
    assert settings.sweep_sanity_posthumous_years == 2
    assert settings.sweep_sanity_min_age_years == 3


@pytest.mark.parametrize(
    "key",
    [
        "SWEEP_SANITY_MAX_FILMS_PER_DAY",
        "SWEEP_SANITY_POSTHUMOUS_YEARS",
        "SWEEP_SANITY_MIN_AGE_YEARS",
    ],
)
def test_a_zero_sanity_threshold_fails_the_container_at_boot(monkeypatch, key):
    """None of the three has a coherent zero — a burst bar of 0 holds every attachment ever
    made, and a zero-year date bar holds every credit of everyone TMDB has a date for. Turning
    one off is a code change, which is the right cost for removing a defacement check."""
    _set_required(monkeypatch)
    monkeypatch.setenv(key, "0")
    with pytest.raises(ValidationError):
        Settings()  # pyright: ignore[reportCallIssue]


def test_settings_reuse_credits_snapshots_for_twelve_hours_by_default(monkeypatch):
    """Long enough to cover a rerun by hand the same day, short enough that tomorrow's sweep
    finds every snapshot stale and walks the whole seed set (spec §4.4, NEU-2651)."""
    _set_required(monkeypatch)
    monkeypatch.delenv("SWEEP_ENUMERATE_REUSE_HOURS", raising=False)
    assert Settings().sweep_enumerate_reuse_hours == 12  # pyright: ignore[reportCallIssue]


def test_db_pool_defaults_are_explicit(monkeypatch):
    """NEU-2271, D-2271.3: 10 + 20 against Postgres's 100, and a 3 s checkout wait rather than
    SQLAlchemy's 30 s — a request that can't get a connection fails fast as a 503."""
    _set_required(monkeypatch)
    for key in ("DB_POOL_SIZE", "DB_MAX_OVERFLOW", "DB_POOL_TIMEOUT"):
        monkeypatch.delenv(key, raising=False)
    s = Settings()  # type: ignore[call-arg]
    assert (s.db_pool_size, s.db_max_overflow, s.db_pool_timeout) == (10, 20, 3.0)


def test_db_pool_settings_read_their_env_vars(monkeypatch):
    _set_required(monkeypatch)
    monkeypatch.setenv("DB_POOL_SIZE", "4")
    monkeypatch.setenv("DB_MAX_OVERFLOW", "0")
    monkeypatch.setenv("DB_POOL_TIMEOUT", "0.5")
    s = Settings()  # type: ignore[call-arg]
    assert (s.db_pool_size, s.db_max_overflow, s.db_pool_timeout) == (4, 0, 0.5)


def test_the_in_flight_cap_defaults_to_the_pool(monkeypatch):
    """NEU-2291, D-2285.2: 30, measured by NEU-2286. The process saturates at ~10 in flight, so
    past that a slot adds only waiting; at the pool's 30 an admitted request never waits for a
    connection, and every overload answer is an immediate shed rather than a 3 s pool 503."""
    _set_required(monkeypatch)
    for key in ("MAX_IN_FLIGHT_REQUESTS", "DB_POOL_SIZE", "DB_MAX_OVERFLOW"):
        monkeypatch.delenv(key, raising=False)
    s = Settings()  # type: ignore[call-arg]
    assert s.max_in_flight_requests == 30
    assert s.max_in_flight_requests == s.db_pool_size + s.db_max_overflow


def test_the_in_flight_cap_reads_its_env_var(monkeypatch):
    _set_required(monkeypatch)
    monkeypatch.setenv("MAX_IN_FLIGHT_REQUESTS", "5")
    s = Settings()  # type: ignore[call-arg]
    assert s.max_in_flight_requests == 5


def test_the_app_engine_is_built_from_the_pool_settings():
    """`db.py` passes the three settings through; nothing else sizes the pool."""
    from upmovies.config import get_settings
    from upmovies.db import engine

    settings = get_settings()
    pool = engine.pool
    assert pool.size() == settings.db_pool_size  # type: ignore[attr-defined]
    assert pool._max_overflow == settings.db_max_overflow  # type: ignore[attr-defined]
    assert pool._timeout == settings.db_pool_timeout  # type: ignore[attr-defined]


def test_account_deletion_grace_defaults_to_fourteen_days(monkeypatch):
    """AM-13: the grace period the frontend's delete copy also quotes."""
    _set_required(monkeypatch)
    monkeypatch.delenv("ACCOUNT_DELETION_GRACE_DAYS", raising=False)
    assert Settings().account_deletion_grace_days == 14  # type: ignore[call-arg]


def test_the_waitlist_is_open_by_default(monkeypatch):
    """WL-16: open is the state every deployment runs in until billing ships, so nothing has
    to be set by hand in Coolify."""
    _set_required(monkeypatch)
    monkeypatch.delenv("WAITLIST_OPEN", raising=False)
    assert Settings().waitlist_open is True  # type: ignore[call-arg]


def test_waitlist_open_reads_from_env(monkeypatch):
    _set_required(monkeypatch)
    monkeypatch.setenv("WAITLIST_OPEN", "false")
    assert Settings().waitlist_open is False  # type: ignore[call-arg]


def test_the_free_follow_limit_defaults_to_five(monkeypatch):
    """FT-3: one number across all four kinds."""
    _set_required(monkeypatch)
    monkeypatch.delenv("FREE_FOLLOW_LIMIT", raising=False)
    assert Settings().free_follow_limit == 5  # type: ignore[call-arg]


def test_a_free_follow_limit_of_zero_is_refused(monkeypatch):
    """Zero would be a free account that can follow nothing, the locked account ADR-0039
    removed."""
    _set_required(monkeypatch)
    monkeypatch.setenv("FREE_FOLLOW_LIMIT", "0")
    with pytest.raises(ValidationError):
        Settings()  # type: ignore[call-arg]


def test_a_zero_day_deletion_grace_is_refused(monkeypatch):
    """A grace of zero would be the immediate delete ADR-0030 replaced."""
    _set_required(monkeypatch)
    monkeypatch.setenv("ACCOUNT_DELETION_GRACE_DAYS", "0")
    with pytest.raises(ValidationError):
        Settings()  # type: ignore[call-arg]


def test_an_unverified_account_is_purged_after_thirty_days_by_default(monkeypatch):
    """FT-22: the number the privacy policy gives (NEU-3475)."""
    _set_required(monkeypatch)
    monkeypatch.delenv("UNVERIFIED_PURGE_DAYS", raising=False)
    assert Settings().unverified_purge_days == 30  # type: ignore[call-arg]


def test_a_zero_day_unverified_purge_is_refused(monkeypatch):
    """Zero would purge an account before its owner could open the mail."""
    _set_required(monkeypatch)
    monkeypatch.setenv("UNVERIFIED_PURGE_DAYS", "0")
    with pytest.raises(ValidationError):
        Settings()  # type: ignore[call-arg]


# --- secrets never reach a repr (NEU-3008) ---------------------------------------------------

# A credential field, by name, so a new one is held to the rule the day it is declared: the
# database URLs, every Kuma push URL (its path is the push token), and every `*_key`,
# `*_secret`, `*_token`, `*password` and `*dsn`. A credential named outside these patterns
# escapes both tests below, so name one into them.
_SECRET_FIELD = re.compile(
    r"^(database_url|test_database_url|healthcheck_\w+_url)$|(_key|_secret|_token|password|dsn)$"
)


def _secret_fields() -> list[str]:
    return [name for name in Settings.model_fields if _SECRET_FIELD.search(name)]


def test_the_secret_pattern_still_finds_every_known_secret():
    """Guards the pattern itself: a rename it stops matching would drop a field from both tests
    below without failing either."""
    assert {
        "database_url",
        "test_database_url",
        "admin_token",
        "anthropic_api_key",
        "deepinfra_api_key",
        "deepseek_api_key",
        "healthcheck_daily_url",
        "healthcheck_hourly_url",
        "healthcheck_sweep_url",
        "healthcheck_providers_url",
        "healthcheck_notify_url",
        "healthcheck_digest_daily_url",
        "healthcheck_digest_weekly_url",
        "healthcheck_purge_url",
        "healthcheck_images_url",
        "images_secret_access_key",
        "ssr_origin_secret",
        "turnstile_secret",
        "resend_api_key",
        "stripe_secret_key",
        "stripe_webhook_secret",
    } <= set(_secret_fields())


@pytest.mark.parametrize("name", _secret_fields())
def test_every_secret_field_is_a_secret_str(name: str):
    """A plain `str` reprs its value, and Sentry sends the repr of every frame local."""
    annotation = Settings.model_fields[name].annotation
    assert annotation in (SecretStr, SecretStr | None), f"{name} is {annotation}"


def test_the_settings_repr_carries_no_secret_value(monkeypatch):
    """What Bugsink received: the repr of a `settings` local, 4,708 characters with every
    credential in it (Bugsink event `67888699`)."""
    _set_required(monkeypatch)
    values = {name: f"sentinel-{name}-3008" for name in _secret_fields()}
    for name, value in values.items():
        alias = Settings.model_fields[name].alias
        assert alias is not None
        monkeypatch.setenv(alias, value)

    s = Settings()  # type: ignore[call-arg]

    assert {name: getattr(s, name).get_secret_value() for name in values} == values
    shown = repr(s)
    assert [name for name, value in values.items() if value in shown] == []


@pytest.mark.parametrize(
    ("secret", "expected"), [(None, None), (SecretStr(""), None), (SecretStr("x"), "x")]
)
def test_secret_value_reads_an_empty_secret_as_unset(secret: SecretStr | None, expected):
    assert secret_value(secret) == expected
