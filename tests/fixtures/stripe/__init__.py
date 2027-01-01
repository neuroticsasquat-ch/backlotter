"""Stripe's objects as its API sends them, for tests that mock `StripeGateway`'s calls.

Each JSON file is Stripe's own sample object (`fixtures3.json` in github.com/stripe/openapi, for
the API version the SDK pins), with the IDs, amounts and dates set to tell one story: `cus_1`
pays $4 a month for `sub_1`, whose period runs from 2099-01-01 to 2099-02-01, with charge `ch_1`
of payment `pi_1` on invoice `in_1`. `checkout_session` is another purchase, just completed by
an account in the US: `sub_2` for `cus_2`. They are not recordings: no Stripe account existed when
they were made.

The dates are far ahead so that access a test gives is access now."""

import copy
import json
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Any

PERIOD_START = datetime(2099, 1, 1, tzinfo=UTC)
PERIOD_END = datetime(2099, 2, 1, tzinfo=UTC)


@cache
def _file(name: str) -> dict[str, Any]:
    return json.loads((Path(__file__).parent / f"{name}.json").read_text())


def stripe_object(name: str, **overrides: Any) -> dict[str, Any]:
    """A copy of the sample `name`, with top-level fields replaced."""
    return {**copy.deepcopy(_file(name)), **overrides}


def ts(moment: datetime) -> int:
    return int(moment.timestamp())
