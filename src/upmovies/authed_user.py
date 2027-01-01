"""The signed-in account as every authed reply carries it (`AuthedUserOut`).

Its own module, like `auth_cookies`, because two routers build it: the auth routes that sign
someone in, and `/me`. The frontend writes any of those replies into the one place it reads the
account from, so a field only `GET /me` filled in would disappear at the next sign-in or rename."""

from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.app.dto import AuthedUserOut, SubscriptionOut
from upmovies.app.entitlements import is_entitled
from upmovies.app.models import User
from upmovies.app.onboarding import is_onboarded
from upmovies.app.verification import is_verified
from upmovies.billing import subscription_repo
from upmovies.billing.models import Subscription


async def authed_user_out(
    db: AsyncSession, user: User, *, csrf_token: str, free_follow_limit: int
) -> AuthedUserOut:
    """`free_follow_limit` is the caller's `Settings.free_follow_limit`: it is answered as the
    account's `follow_limit` while the account is free, and an entitled account's is null."""
    entitled = is_entitled(user)
    subscription = await subscription_repo.get_by_user_id(db, user.id)
    return AuthedUserOut(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        is_admin=user.is_admin,
        email_verified=is_verified(user),
        entitled=entitled,
        entitled_until=user.entitled_until,
        onboarded=is_onboarded(user),
        subscription=_subscription_out(subscription) if subscription is not None else None,
        follow_limit=None if entitled else free_follow_limit,
        created_at=user.created_at,
        csrf_token=csrf_token,
    )


def _subscription_out(subscription: Subscription) -> SubscriptionOut:
    return SubscriptionOut(
        status=subscription.status,
        plan=subscription.plan,
        current_period_end=subscription.current_period_end,
        cancel_at_period_end=subscription.cancel_at_period_end,
        trial_end=subscription.trial_end,
        # While past due, what is paid for is the grace period (SB-11).
        grace_until=subscription.paid_until if subscription.status == "past_due" else None,
    )
