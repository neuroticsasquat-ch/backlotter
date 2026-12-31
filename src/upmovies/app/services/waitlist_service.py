"""The waitlist: who is waiting to be told that subscriptions open (WL-1).

The rule this module keeps is WL-8's: *an address held by an account never has a bare entry*,
so each person has one entry at most. The visitor join keeps it by joining an account-held
address as that account (`join_as_visitor`). Signup keeps it by adopting the bare entry for the
new address (`adopt_on_signup`). Email change keeps it by absorbing the bare entry for the
address the account moves to (`absorb_on_email_change`, WL-11).

An account joins and leaves as itself through `/me/waitlist` (WL-12): `join_as_account` and
`leave_as_account`. Neither touches an address, so neither takes the lock below.

An admin reads the list a page at a time and deletes an entry by its id through
`/admin/waitlist` (WL-20): `list_entries` and `remove_by_id`. The delete is how a visitor who
writes to the privacy inbox before any mail exists is taken off (WL-14).

Joining sends no mail (WL-5); the launch notice is `launch_notice_service`'s. `join_as_visitor`,
`join_as_account`, `leave_as_account`, `remove_by_token` and `remove_by_id` commit, each the
whole of its route's transaction.
`adopt_on_signup` and `absorb_on_email_change` flush into their caller's transaction, so the
entry changes hands in the same commit that creates the account or moves its address, or not
at all.

The three writes that keep WL-8 take a transaction-scoped lock on the address first
(`waitlist_repo.lock_address`). Without it, a join that read the address as free while a signup
or an email change onto it was still uncommitted would write a bare entry beside the account.
With it, whichever runs second waits for the first to commit and then sees what it wrote: the
join finds the account, or the signup or email change finds the entry."""

import logging
from datetime import datetime
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.app import tokens
from upmovies.app.errors import NotFound
from upmovies.app.models import User
from upmovies.app.repos import user_repo, waitlist_repo
from upmovies.app.repos.waitlist_repo import ListedEntry

logger = logging.getLogger(__name__)


async def join_as_visitor(db: AsyncSession, *, email: str) -> None:
    """Put `email` on the waitlist, and commit.

    The answer is the same whatever was there before (WL-9): a new address gets a bare entry,
    an address already on the list is left as it is, and an address an account holds gets that
    account's held entry rather than a bare one (WL-8). The route answers 204 for all three,
    and nothing here tells the caller which it was."""
    await waitlist_repo.lock_address(db, email=email)
    user = await user_repo.get_by_email(db, email)
    token = tokens.new_waitlist_remove_token()
    if user is None:
        await waitlist_repo.ensure_bare(db, email=email, remove_token=token)
    else:
        await waitlist_repo.ensure_held(db, user_id=user.id, remove_token=token)
    await db.commit()


async def adopt_on_signup(db: AsyncSession, *, user_id: UUID, email: str) -> None:
    """Hand the bare entry for a new account's address, if there is one, to that account
    (WL-10). The person is still owed the launch notice: getting an account does not end the
    wait. No commit: called inside signup's transaction, after the user row exists."""
    await waitlist_repo.lock_address(db, email=email)
    await waitlist_repo.adopt_bare(db, email=email, user_id=user_id)


async def remove_by_token(db: AsyncSession, *, token: str) -> None:
    """Delete the entry whose remove link carries `token`, and commit (WL-13).

    Says nothing about whether there was one: deleting the row is what makes a second click
    on the same link an unknown token, and both must answer alike. No address lock: a delete
    by token cannot write the bare entry beside an account that the lock exists to prevent."""
    await waitlist_repo.delete_by_remove_token(db, remove_token=token)
    await db.commit()


async def absorb_on_email_change(db: AsyncSession, *, user_id: UUID, email: str) -> None:
    """Fold the bare entry for `email`, the address the account `user_id` is moving to, into
    that account (WL-11). An account already on the list keeps its own entry and the bare one
    is deleted; otherwise the bare one becomes its held entry, keeping its id, token and the
    date it was joined. Either way a launch notice already sent stays sent. No commit: called
    inside the email change's transaction, which moves the address.

    Delete, then insert on conflict, rather than reading for a held entry and then
    `adopt_bare`: `join_as_account` takes no lock, so the account's own join can commit between
    that read and the update, which would then break `uq_waitlist_entry_user_id`."""
    await waitlist_repo.lock_address(db, email=email)
    bare = await waitlist_repo.take_bare(db, email=email)
    if bare is not None:
        await waitlist_repo.ensure_held_as(
            db,
            user_id=user_id,
            entry_id=bare.id,
            remove_token=bare.remove_token,
            created_at=bare.created_at,
            launch_notice_sent_at=bare.launch_notice_sent_at,
        )


async def joined_at(db: AsyncSession, *, user_id: UUID) -> datetime | None:
    """When the account `user_id` joined the waitlist, or None if it is not on it."""
    entry = await waitlist_repo.get_held(db, user_id=user_id)
    return None if entry is None else entry.created_at


async def join_as_account(db: AsyncSession, *, user_id: UUID) -> datetime | None:
    """Put the account `user_id` on the waitlist as itself, and commit; answer when it joined
    (WL-12). Idempotent: an account already on it keeps its entry and its date.

    Neither verification (WL-6) nor entitlement is asked: which accounts are offered the
    control is the frontend's question. The date is read back after the commit, so a leave
    racing the join is reported as what it left: None."""
    await waitlist_repo.ensure_held(
        db, user_id=user_id, remove_token=tokens.new_waitlist_remove_token()
    )
    await db.commit()
    return await joined_at(db, user_id=user_id)


async def leave_as_account(db: AsyncSession, *, user_id: UUID) -> None:
    """Take the account `user_id` off the waitlist, and commit (WL-12). An account not on it
    is left as it is: leaving twice answers alike."""
    await waitlist_repo.delete_held(db, user_id=user_id)
    await db.commit()


async def list_entries(
    db: AsyncSession, *, limit: int, offset: int
) -> tuple[list[ListedEntry], int, int]:
    """One page of the waitlist for the admin page (WL-20), newest first, with the total the
    page was drawn from and how many of that total have not been sent the launch notice (SB-17)."""
    return await waitlist_repo.list_page(db, limit=limit, offset=offset)


async def remove_by_id(db: AsyncSession, *, entry_id: UUID, removed_by: User) -> None:
    """Delete the entry `entry_id`, bare or held, commit, and record who did it (WL-20).
    `NotFound` if there is no such entry.

    No address lock, for `remove_by_token`'s reason. The audit line names the entry by id and
    never by address: the address is what the person asked to have removed."""
    if not await waitlist_repo.delete_by_id(db, entry_id=entry_id):
        raise NotFound()
    await db.commit()
    logger.info("waitlist entry_id=%s deleted by admin_id=%s", entry_id, removed_by.id)
