"""The waitlist: who is waiting to be told that subscriptions open (WL-1).

The rule this module keeps is WL-8's: *an address held by an account never has a bare entry*,
so each person has one entry at most. The visitor join keeps it by joining an account-held
address as that account (`join_as_visitor`). Signup keeps it by adopting the bare entry for the
new address (`adopt_on_signup`). Email change (WL-11) keeps it too, from M3, and takes the same
lock on the new address that these two do.

Joining sends no mail (WL-5). Nothing here commits but `join_as_visitor` and `remove_by_token`,
each the whole of its route's transaction. `adopt_on_signup` flushes into signup's
transaction, so the entry changes hands in the same commit that creates the account, or not at
all.

Both take a transaction-scoped lock on the address first (`waitlist_repo.lock_address`). Without
it, a join that read the address as free while a signup for it was still uncommitted would write
a bare entry beside the new account. With it, whichever runs second waits for the first to
commit and then sees what it wrote: the join finds the account, or the signup finds the entry."""

from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from upmovies.app import tokens
from upmovies.app.repos import user_repo, waitlist_repo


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
