"""Which arrangement the link stage runs, and the boot check on it (NEU-3047, ADR-0035).

`LINK_ARRANGEMENT` is `today` (the default) or `identity>cluster-news`. Under the second the
link stage asks the inference service before the link call, so it needs `ML_SERVICE_URL`; and
the reject rule may not be `on`, a pair nobody scored whose audit sample would compare a rule
rejection with an identity-only answer (D-3047.11).

`validate_arrangement_configuration` runs where `validate_stage_configuration` does: the API's
lifespan and `pipeline_run`. It makes no network call, so neither resource's deploy depends on
the service being up.
"""

from upmovies.config import Settings

TODAY = "today"
IDENTITY_CLUSTER_NEWS = "identity>cluster-news"


class ArrangementConfigurationError(RuntimeError):
    """The arrangement cannot run as configured."""


def validate_arrangement_configuration(settings: Settings) -> None:
    """Refuse `identity>cluster-news` with no service URL or with the reject rule `on`.
    Collects both faults before raising, so one failed boot names every one."""
    if settings.link_arrangement != IDENTITY_CLUSTER_NEWS:
        return
    problems = []
    if not (settings.ml_service_url or "").strip():
        problems.append("LINK_ARRANGEMENT=identity>cluster-news needs ML_SERVICE_URL")
    if settings.link_rule_reject_mode == "on":
        problems.append(
            "LINK_ARRANGEMENT=identity>cluster-news refuses LINK_RULE_REJECT_MODE=on "
            "(keep it in shadow, D-3047.11)"
        )
    if problems:
        raise ArrangementConfigurationError(
            "link arrangement configuration is unusable:\n  " + "\n  ".join(problems)
        )
