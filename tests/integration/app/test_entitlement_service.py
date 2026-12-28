"""`entitlement_service.recompute`, the one writer of `app.user.entitled_until` (SB-10)."""

from datetime import UTC, datetime

import pytest

from upmovies.app.models import User
from upmovies.app.services import entitlement_service

EARLIER = datetime(2098, 1, 1, tzinfo=UTC)
LATER = datetime(2099, 1, 1, tzinfo=UTC)


@pytest.mark.parametrize(
    ("comp_until", "paid_until", "expected"),
    [
        pytest.param(EARLIER, None, EARLIER, id="comp only"),
        pytest.param(None, EARLIER, EARLIER, id="paid only"),
        pytest.param(LATER, EARLIER, LATER, id="both, comp later"),
        pytest.param(EARLIER, LATER, LATER, id="both, paid later"),
        pytest.param(None, None, None, id="neither"),
    ],
)
async def test_access_runs_to_the_later_of_the_comp_and_the_paid_side(
    session, make_user, make_subscription, comp_until, paid_until, expected
):
    # Starts from a date neither side gives, so every case shows a write.
    user = await make_user(entitled_until=datetime(2050, 1, 1, tzinfo=UTC))
    user.comp_until = comp_until
    if paid_until is not None:
        await make_subscription(user, paid_until=paid_until)

    await entitlement_service.recompute(session, user)
    await session.commit()

    await session.refresh(user)
    assert user.entitled_until == expected


async def test_an_account_whose_subscription_has_no_paid_date_keeps_its_comp(
    session, make_user, make_subscription
):
    user = await make_user()
    user.comp_until = EARLIER
    await make_subscription(user, status="incomplete", paid_until=None)

    await entitlement_service.recompute(session, user)

    assert user.entitled_until == EARLIER


async def test_lowering_the_paid_side_never_shortens_a_longer_comp(
    session, make_user, make_subscription
):
    user = await make_user()
    user.comp_until = EARLIER
    subscription = await make_subscription(user, paid_until=LATER)
    await entitlement_service.recompute(session, user)
    assert user.entitled_until == LATER

    # A refund: the paid side ends now (SB-11), and the comp is what is left.
    subscription.paid_until = datetime(2020, 1, 1, tzinfo=UTC)
    await entitlement_service.recompute(session, user)
    await session.commit()

    await session.refresh(user)
    assert user.entitled_until == EARLIER
    assert user.comp_until == EARLIER


async def test_a_comp_committed_since_the_account_was_loaded_still_counts(
    session, session_factory, make_user, make_subscription
):
    """The two sides have separate writers. One that loaded the account before the other
    committed must not derive the date from the copy it holds."""
    user = await make_user()
    await make_subscription(user, paid_until=EARLIER)

    async with session_factory() as other:
        theirs = await other.get(User, user.id)
        assert theirs is not None
        theirs.comp_until = LATER
        await other.commit()

    await entitlement_service.recompute(session, user)

    assert user.entitled_until == LATER


async def test_revoking_ends_a_comp_given_since_the_account_was_loaded(
    session, session_factory, make_user
):
    """The copy this session holds already says "no comp", so ending it looks like no change.
    The comp another admin has just committed must still go."""
    admin = await make_user(email="admin@example.com", is_admin=True)
    user = await make_user()
    async with session_factory() as other:
        await entitlement_service.grant(other, user_id=user.id, comp_until=LATER, granted_by=admin)

    account = await entitlement_service.revoke(session, user_id=user.id, revoked_by=admin)

    assert account.user.comp_until is None
    assert account.user.entitled_until is None
