"""`/admin/waitlist` (NEU-2634, WL-20): an admin reads the waitlist a page at a time and deletes
an entry by its id."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import event, select

from upmovies.app import tokens
from upmovies.app.models import User, WaitlistEntry
from upmovies.app.repos import invite_repo
from upmovies.app.services import invite_service
from upmovies.db import engine as app_engine

DAY = datetime(2026, 11, 1, tzinfo=UTC)


async def _add_bare(session, email: str, joined_at: datetime) -> WaitlistEntry:
    entry = WaitlistEntry(
        email=email, remove_token=tokens.new_waitlist_remove_token(), created_at=joined_at
    )
    session.add(entry)
    await session.commit()
    return entry


async def _add_held(session, user: User, joined_at: datetime) -> WaitlistEntry:
    entry = WaitlistEntry(
        user_id=user.id, remove_token=tokens.new_waitlist_remove_token(), created_at=joined_at
    )
    session.add(entry)
    await session.commit()
    return entry


async def _entry_ids(session) -> set[UUID]:
    rows = await session.execute(select(WaitlistEntry.id))
    return set(rows.scalars())


# --- auth -----------------------------------------------------------------------------------


async def test_list_requires_a_session(client):
    r = await client.get("/admin/waitlist")
    assert r.status_code == 401
    assert r.json()["detail"] == "auth_required"


async def test_delete_requires_a_session(client):
    r = await client.delete(f"/admin/waitlist/{uuid4()}")
    assert r.status_code == 401
    assert r.json()["detail"] == "auth_required"


async def test_list_is_forbidden_to_a_non_admin(authed_client):
    r = await authed_client.get("/admin/waitlist")
    assert r.status_code == 403
    assert r.json()["detail"] == "admin_required"


async def test_delete_is_forbidden_to_a_non_admin(authed_client, session):
    entry = await _add_bare(session, "visitor@example.com", DAY)

    r = await authed_client.delete(f"/admin/waitlist/{entry.id}")

    assert r.status_code == 403
    assert r.json()["detail"] == "admin_required"
    assert await _entry_ids(session) == {entry.id}


async def test_delete_requires_the_csrf_header(admin_authed_client, session):
    entry = await _add_bare(session, "visitor@example.com", DAY)
    del admin_authed_client.headers["X-CSRF-Token"]

    r = await admin_authed_client.delete(f"/admin/waitlist/{entry.id}")

    assert r.status_code == 403
    assert r.json()["detail"] == "csrf_invalid"
    assert await _entry_ids(session) == {entry.id}


# --- listing --------------------------------------------------------------------------------


async def test_list_returns_bare_and_held_entries_newest_first(
    admin_authed_client, session, make_user
):
    user = await make_user(email="held@example.com")
    oldest = await _add_bare(session, "first@example.com", DAY)
    held = await _add_held(session, user, DAY + timedelta(days=1))
    newest = await _add_bare(session, "third@example.com", DAY + timedelta(days=2))

    r = await admin_authed_client.get("/admin/waitlist")

    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 3
    assert [i["id"] for i in body["items"]] == [str(newest.id), str(held.id), str(oldest.id)]
    assert body["items"][0] == {
        "id": str(newest.id),
        "email": "third@example.com",
        "user_id": None,
        "joined_at": "2026-11-03T00:00:00Z",
        "outstanding_invite_code": None,
        "launch_notice_sent_at": None,
    }
    assert body["items"][1]["user_id"] == str(user.id)


async def test_a_held_entry_shows_its_accounts_current_address(
    admin_authed_client, session, make_user
):
    user = await make_user(email="old@example.com")
    await _add_held(session, user, DAY)
    user.email = "new@example.com"
    await session.commit()

    r = await admin_authed_client.get("/admin/waitlist")

    [item] = r.json()["items"]
    assert item["email"] == "new@example.com"
    assert item["user_id"] == str(user.id)


async def test_total_counts_every_entry_when_the_page_is_shorter(admin_authed_client, session):
    for n in range(3):
        await _add_bare(session, f"v{n}@example.com", DAY + timedelta(days=n))

    first = await admin_authed_client.get("/admin/waitlist", params={"limit": 2})
    second = await admin_authed_client.get("/admin/waitlist", params={"limit": 2, "offset": 2})

    assert first.json()["total"] == 3
    assert [i["email"] for i in first.json()["items"]] == ["v2@example.com", "v1@example.com"]
    assert second.json()["total"] == 3
    assert [i["email"] for i in second.json()["items"]] == ["v0@example.com"]


async def test_an_empty_list(admin_authed_client):
    r = await admin_authed_client.get("/admin/waitlist")
    assert r.json() == {"total": 0, "launch_notice_unsent": 0, "items": []}


async def test_the_list_says_who_was_sent_the_launch_notice_and_how_many_were_not(
    admin_authed_client, session
):
    """The count is of the whole list, not the page: it is what the confirm step states before a
    mail that cannot be recalled (SB-17, NEU-3410)."""
    for n in range(3):
        await _add_bare(session, f"v{n}@example.com", DAY + timedelta(days=n))
    sent = await _add_bare(session, "sent@example.com", DAY + timedelta(days=3))
    sent.launch_notice_sent_at = DAY + timedelta(days=30)
    await session.commit()

    r = await admin_authed_client.get("/admin/waitlist", params={"limit": 2})

    body = r.json()
    assert (body["total"], body["launch_notice_unsent"]) == (4, 3)
    assert [(i["email"], i["launch_notice_sent_at"]) for i in body["items"]] == [
        ("sent@example.com", "2026-12-01T00:00:00Z"),
        ("v2@example.com", None),
    ]


async def test_limit_is_capped_at_500(admin_authed_client):
    assert (await admin_authed_client.get("/admin/waitlist?limit=500")).status_code == 200
    assert (await admin_authed_client.get("/admin/waitlist?limit=501")).status_code == 422


# --- outstanding invite ---------------------------------------------------------------------


async def test_outstanding_invite_is_the_newest_unconsumed_one_hinted_to_the_address(
    admin_authed_client, session, make_invite
):
    await _add_bare(session, "visitor@example.com", DAY)
    await make_invite(email_hint="someone-else@example.com")
    await make_invite(email_hint="visitor@example.com")
    newest = await make_invite(email_hint="Visitor@Example.com")

    r = await admin_authed_client.get("/admin/waitlist")

    [item] = r.json()["items"]
    assert item["outstanding_invite_code"] == newest


async def test_a_held_entry_matches_invites_by_its_accounts_address(
    admin_authed_client, session, make_user, make_invite
):
    user = await make_user(email="held@example.com")
    await _add_held(session, user, DAY)
    code = await make_invite(email_hint="held@example.com")

    r = await admin_authed_client.get("/admin/waitlist")

    [item] = r.json()["items"]
    assert item["outstanding_invite_code"] == code


async def test_a_consumed_invite_is_not_outstanding(
    admin_authed_client, session, make_user, make_invite
):
    await _add_bare(session, "visitor@example.com", DAY)
    code = await make_invite(email_hint="visitor@example.com")
    spender = await make_user(email="spender@example.com")
    invite = await invite_repo.get(session, code)
    assert invite is not None
    await invite_service.consume(session, invite=invite, user_id=spender.id, now=DAY)
    await session.commit()

    r = await admin_authed_client.get("/admin/waitlist")

    [item] = r.json()["items"]
    assert item["outstanding_invite_code"] is None


async def test_the_list_issues_the_same_number_of_queries_for_any_page_length(
    admin_authed_client, session, make_user, make_invite
):
    async def _statements() -> int:
        count = 0

        def _count(*_args) -> None:
            nonlocal count
            count += 1

        # The request runs against the app's own engine, not the fixture's.
        event.listen(app_engine.sync_engine, "before_cursor_execute", _count)
        try:
            r = await admin_authed_client.get("/admin/waitlist")
        finally:
            event.remove(app_engine.sync_engine, "before_cursor_execute", _count)
        assert r.status_code == 200
        return count

    await _add_bare(session, "v0@example.com", DAY)
    one_row = await _statements()

    for n in range(1, 6):
        await _add_bare(session, f"v{n}@example.com", DAY + timedelta(days=n))
        await make_invite(email_hint=f"v{n}@example.com")
    for n in range(3):
        user = await make_user(email=f"held{n}@example.com")
        await _add_held(session, user, DAY + timedelta(days=10 + n))
    nine_rows = await _statements()

    assert nine_rows == one_row


# --- deleting -------------------------------------------------------------------------------


async def test_delete_removes_a_bare_entry(admin_authed_client, session):
    gone = await _add_bare(session, "gone@example.com", DAY)
    kept = await _add_bare(session, "kept@example.com", DAY)

    r = await admin_authed_client.delete(f"/admin/waitlist/{gone.id}")

    assert r.status_code == 204
    assert r.content == b""
    assert await _entry_ids(session) == {kept.id}


async def test_delete_removes_a_held_entry_and_leaves_the_account(
    admin_authed_client, session, make_user
):
    user = await make_user(email="held@example.com")
    entry = await _add_held(session, user, DAY)

    r = await admin_authed_client.delete(f"/admin/waitlist/{entry.id}")

    assert r.status_code == 204
    assert await _entry_ids(session) == set()
    assert await session.scalar(select(User.id).where(User.id == user.id)) == user.id


async def test_delete_of_an_unknown_id_is_404(admin_authed_client, session):
    entry = await _add_bare(session, "visitor@example.com", DAY)

    r = await admin_authed_client.delete(f"/admin/waitlist/{uuid4()}")

    assert r.status_code == 404
    assert r.json()["detail"] == "waitlist_entry_not_found"
    assert await _entry_ids(session) == {entry.id}
