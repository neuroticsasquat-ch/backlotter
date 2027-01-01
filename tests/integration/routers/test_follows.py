"""`/me/follows` (D-10): the follow graph's CRUD, open to every signed-in account, with a
verified address to follow and the follow limit on a free account (FT-2 to FT-4)."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select, text

from tests.fixtures.catalog import add_film
from tests.fixtures.users import ENTITLED_UNTIL, _build_authed_client
from upmovies.app.errors import NotFound
from upmovies.app.models import Follow, User
from upmovies.app.services import follow_service
from upmovies.catalog.models import Person


def film_uuid() -> str:
    """A well-formed film id that names nothing: it passes `normalise_entity_id` and then
    finds no row, which is how the routes' 404 is reached rather than their 422."""
    return str(uuid4())


@pytest.fixture
async def film(session):
    f = await add_film(session, tmdb_id=550)
    await session.commit()
    return f


# --- the gate ------------------------------------------------------------------------------


async def test_list_requires_auth(client):
    r = await client.get("/me/follows")
    assert r.status_code == 401


@pytest.mark.parametrize("method", ["POST", "PATCH", "DELETE", "PUT"])
async def test_every_write_requires_auth(client, method):
    path = {"POST": "/me/follows", "PUT": "/me/follows/person/1/live"}.get(
        method, "/me/follows/person/1"
    )
    r = await client.request(method, path, json={"entity_type": "person", "entity_id": "1"})
    assert r.status_code == 401


# --- the free account (FT-2, FT-3) -----------------------------------------------------------


async def _add_people(session, ids) -> None:
    session.add_all(Person(id=i, name=f"Person {i}") for i in ids)
    await session.commit()


async def _hold_follows(session, user, ids) -> None:
    """Rows written directly: what the account already holds is the setup, not the subject."""
    session.add_all(
        Follow(user_id=user.id, entity_type="person", entity_id=str(i), source="manual")
        for i in ids
    )
    await session.commit()


async def _follow_count(session, user) -> int:
    count = await session.scalar(
        select(func.count()).select_from(Follow).where(Follow.user_id == user.id)
    )
    return count or 0


def _follow_person(client, person_id: int):
    return client.post("/me/follows", json={"entity_type": "person", "entity_id": str(person_id)})


async def test_a_free_account_reads_its_follows(free_client, session):
    await _add_people(session, [1])
    await _hold_follows(session, free_client.user, [1])

    r = await free_client.get("/me/follows")

    assert r.status_code == 200
    assert [f["entity_id"] for f in r.json()["items"]] == ["1"]


async def test_a_free_accounts_fifth_follow_is_made_and_its_sixth_refused(free_client, session):
    await _add_people(session, range(1, 7))

    made = [(await _follow_person(free_client, i)).status_code for i in range(1, 6)]
    sixth = await _follow_person(free_client, 6)

    assert made == [201] * 5
    assert sixth.status_code == 403
    assert sixth.json()["detail"] == "follow_limit_reached"
    assert await _follow_count(session, free_client.user) == 5

    # One it already holds is still answered, at the limit (FT-3): the button is not an error.
    again = await _follow_person(free_client, 1)
    assert again.status_code == 200

    # And unfollowing one makes room for another.
    assert (await free_client.delete("/me/follows/person/1")).status_code == 204
    assert (await _follow_person(free_client, 6)).status_code == 201


async def test_an_account_holding_seven_that_became_free_is_refused(free_client, session):
    """Dormant follows count (FT-3): with 5 live and 2 dormant the account is over the limit,
    not under it, and what it holds is untouched (FT-5)."""
    await _add_people(session, range(1, 9))
    await _hold_follows(session, free_client.user, range(1, 8))

    r = await _follow_person(free_client, 8)

    assert r.status_code == 403
    assert r.json()["detail"] == "follow_limit_reached"
    assert await _follow_count(session, free_client.user) == 7
    # A repeat of any of the seven is a 200, over the limit as at it.
    assert [(await _follow_person(free_client, i)).status_code for i in (1, 7)] == [200, 200]


async def test_an_entitled_account_is_never_refused(entitled_client, session):
    await _add_people(session, range(1, 9))
    await _hold_follows(session, entitled_client.user, range(1, 8))

    r = await _follow_person(entitled_client, 8)

    assert r.status_code == 201
    assert await _follow_count(session, entitled_client.user) == 8


async def test_the_follow_limit_is_the_setting(free_client, session):
    from upmovies.config import get_settings
    from upmovies.main import app

    await _add_people(session, [1, 2])
    settings = get_settings().model_copy(update={"free_follow_limit": 1})
    app.dependency_overrides[get_settings] = lambda: settings
    try:
        statuses = [(await _follow_person(free_client, i)).status_code for i in (1, 2)]
    finally:
        app.dependency_overrides.pop(get_settings, None)

    assert statuses == [201, 403]


async def _answers_once_both_wait_on_the_row_lock(session, session_factory, user, send_both):
    """Run two requests against the account's row lock: hold it first, wait until both are
    queued behind it, then let go and collect their answers. Without the lock in
    `follow_service.follow` neither request would wait, and this fails saying so."""
    await session.execute(select(User.id).where(User.id == user.id).with_for_update(key_share=True))
    requests = [asyncio.create_task(send) for send in send_both]
    try:
        async with session_factory() as watcher:
            for _ in range(500):
                waiting = await watcher.scalar(
                    text(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE datname = current_database() AND wait_event_type = 'Lock'"
                    )
                )
                if waiting == 2:
                    break
                # End the transaction: Postgres shows one snapshot of `pg_stat_activity` for
                # the length of one, so without this every poll would repeat the first answer.
                await watcher.rollback()
                await asyncio.sleep(0.01)
            else:
                pytest.fail("the two follows never queued behind the account's row lock")
    finally:
        await session.rollback()
    await session.refresh(user)  # the rollback expired it
    return await asyncio.gather(*requests)


async def test_two_concurrent_follows_by_a_free_account_holding_four_leave_it_with_five(
    free_client, session, session_factory
):
    """Whichever request gets the lock first makes the fifth follow, and the other counts
    that follow and is refused."""
    user = free_client.user
    await _add_people(session, range(1, 7))
    await _hold_follows(session, user, range(1, 5))

    answers = await _answers_once_both_wait_on_the_row_lock(
        session, session_factory, user, [_follow_person(free_client, i) for i in (5, 6)]
    )

    assert sorted(r.status_code for r in answers) == [201, 403]
    refused = next(r for r in answers if r.status_code == 403)
    assert refused.json()["detail"] == "follow_limit_reached"
    assert await _follow_count(session, user) == 5


async def test_a_fifth_follow_sent_twice_at_once_is_made_once_and_never_refused(
    free_client, session, session_factory
):
    """A double-clicked button. The request that waited finds the follow the other just made
    and answers it, 200, instead of counting five and saying the limit was reached."""
    user = free_client.user
    await _add_people(session, range(1, 6))
    await _hold_follows(session, user, range(1, 5))

    answers = await _answers_once_both_wait_on_the_row_lock(
        session, session_factory, user, [_follow_person(free_client, 5) for _ in range(2)]
    )

    assert sorted(r.status_code for r in answers) == [200, 201]
    assert await _follow_count(session, user) == 5


# --- a verified address (FT-4) ---------------------------------------------------------------


@pytest.mark.parametrize("entitled_until", [None, ENTITLED_UNTIL], ids=["free", "entitled"])
async def test_an_unverified_account_cannot_follow(session, make_user, entitled_until):
    user = await make_user(email="unverified@example.com", entitled_until=entitled_until)
    await _add_people(session, [1])

    async with await _build_authed_client(session, user) as c:
        r = await _follow_person(c, 1)
        # Reading is not gated by it.
        listed = await c.get("/me/follows")

    assert r.status_code == 403
    assert r.json()["detail"] == "verification_required"
    assert listed.status_code == 200
    assert await _follow_count(session, user) == 0


# --- live and dormant follows, and Make live (FT-6, FT-7) ------------------------------------

MADE_LIVE = datetime(2026, 10, 1, 12, tzinfo=UTC)
"""When the first of `_hold_follows_made_live_in_turn`'s follows was made live."""


async def _hold_follows_made_live_in_turn(session, user, ids) -> None:
    """Each follow made live a day after the one before it and *followed* a day before it, so
    the two orders are opposite and only `live_at` can be what the live rule read. With seven
    on a free account the first two are dormant and the third is the next to go dormant."""
    session.add_all(
        Follow(
            user_id=user.id,
            entity_type="person",
            entity_id=str(i),
            source="manual",
            created_at=MADE_LIVE - timedelta(days=n),
            live_at=MADE_LIVE + timedelta(days=n),
        )
        for n, i in enumerate(ids)
    )
    await session.commit()


def _person(person_id: int) -> dict:
    return {"entity_type": "person", "entity_id": str(person_id)}


async def _listed(client) -> tuple[list[int], list[int], dict]:
    """The list route's answer as (the people that are live, the people that are dormant, the
    body)."""
    r = await client.get("/me/follows")
    assert r.status_code == 200, r.text
    body = r.json()
    live = sorted(int(f["entity_id"]) for f in body["items"] if f["live"])
    dormant = sorted(int(f["entity_id"]) for f in body["items"] if not f["live"])
    return live, dormant, body


async def test_a_free_account_holding_seven_lists_five_live_and_two_dormant(free_client, session):
    await _add_people(session, range(1, 8))
    await _hold_follows_made_live_in_turn(session, free_client.user, range(1, 8))

    live, dormant, body = await _listed(free_client)

    assert (live, dormant) == ([3, 4, 5, 6, 7], [1, 2])
    assert body["limit"] == 5
    # The live follow that has been live longest: the one a Make live would make dormant.
    assert body["next_dormant"] == _person(3)
    by_id = {f["entity_id"]: f for f in body["items"]}
    assert at(by_id["7"]["live_at"]) == MADE_LIVE + timedelta(days=6)
    assert at(by_id["1"]["live_at"]) == MADE_LIVE


async def test_an_entitled_accounts_follows_are_all_live(entitled_client, session):
    await _add_people(session, range(1, 8))
    await _hold_follows_made_live_in_turn(session, entitled_client.user, range(1, 8))

    live, dormant, body = await _listed(entitled_client)

    assert (live, dormant) == ([1, 2, 3, 4, 5, 6, 7], [])
    assert body["limit"] is None
    assert body["next_dormant"] is None


@pytest.mark.parametrize("held", [5, 2], ids=["at the limit", "below it"])
async def test_a_free_account_within_the_limit_has_nothing_to_go_dormant(
    free_client, session, held
):
    people = range(1, held + 1)
    await _add_people(session, people)
    await _hold_follows_made_live_in_turn(session, free_client.user, people)

    live, dormant, body = await _listed(free_client)

    assert (live, dormant) == (list(people), [])
    assert body["limit"] == 5
    assert body["next_dormant"] is None


async def test_follows_made_at_one_instant_go_dormant_by_the_key(free_client, session):
    """An import writes its follows in one statement, so they share both timestamps and only
    the key orders them: the list and `next_dormant` break the tie as the live rule does."""
    await _add_people(session, range(1, 8))
    await _hold_follows(session, free_client.user, range(1, 8))

    live, dormant, body = await _listed(free_client)

    assert (live, dormant) == ([1, 2, 3, 4, 5], [6, 7])
    assert body["next_dormant"] == _person(5)


async def test_make_live_trades_the_dormant_follow_for_the_one_live_longest(free_client, session):
    await _add_people(session, range(1, 8))
    await _hold_follows_made_live_in_turn(session, free_client.user, range(1, 8))
    _, _, before = await _listed(free_client)

    r = await free_client.put("/me/follows/person/1/live")

    assert r.status_code == 200, r.text
    made = r.json()
    assert (made["entity_type"], made["entity_id"], made["name"]) == ("person", "1", "Person 1")
    assert made["live"] is True
    assert datetime.fromisoformat(made["live_at"]) > MADE_LIVE + timedelta(days=6)
    # When it was followed is not what changed.
    assert at(made["created_at"]) == MADE_LIVE

    live, dormant, after = await _listed(free_client)
    # The follow `next_dormant` named is the one that went, and the list names the next.
    assert before["next_dormant"] == _person(3)
    assert (live, dormant) == ([1, 4, 5, 6, 7], [2, 3])
    assert after["next_dormant"] == _person(4)


async def test_make_live_normalises_the_id_like_follow_does(free_client, session):
    await _add_people(session, range(1, 8))
    await _hold_follows_made_live_in_turn(session, free_client.user, range(1, 8))

    r = await free_client.put("/me/follows/person/001/live")

    assert r.status_code == 200
    assert r.json()["entity_id"] == "1"


async def test_make_live_on_an_entitled_account_changes_nothing_anyone_sees(
    entitled_client, session
):
    await _add_people(session, range(1, 8))
    await _hold_follows_made_live_in_turn(session, entitled_client.user, range(1, 8))

    r = await entitled_client.put("/me/follows/person/1/live")

    assert r.status_code == 200
    assert datetime.fromisoformat(r.json()["live_at"]) > MADE_LIVE + timedelta(days=6)
    live, dormant, body = await _listed(entitled_client)
    assert (live, dormant) == ([1, 2, 3, 4, 5, 6, 7], [])
    assert body["next_dormant"] is None


async def test_make_live_of_a_follow_the_account_does_not_hold_is_404(
    free_client, make_user, session
):
    """Another account's follow of the same person is not this account's to make live."""
    other = await make_user(email="other@example.com")
    await _add_people(session, [1])
    await _hold_follows_made_live_in_turn(session, other, [1])

    r = await free_client.put("/me/follows/person/1/live")

    assert r.status_code == 404
    assert r.json()["detail"] == "follow_not_found"
    theirs = await session.get(Follow, (other.id, "person", "1"), populate_existing=True)
    assert theirs is not None and theirs.live_at == MADE_LIVE


async def test_make_live_of_a_follow_unfollowed_meanwhile_writes_nothing(free_client, session):
    """The unfollow that lands between the route's read and its write: the repo says the row
    is gone, which the service answers as not held, and the stale row is not written back."""
    await _add_people(session, [1])
    await _hold_follows_made_live_in_turn(session, free_client.user, [1])
    held = await session.get(Follow, (free_client.user.id, "person", "1"))
    assert held is not None
    real_get = follow_service.follow_repo.get

    async def get_then_lose_it(db, **key):
        found = await real_get(db, **key)
        await db.execute(delete(Follow).where(Follow.user_id == free_client.user.id))
        return found

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(follow_service.follow_repo, "get", get_then_lose_it)
        with pytest.raises(NotFound):
            await follow_service.make_live(
                session, user=free_client.user, entity_type="person", entity_id="1"
            )

    await session.rollback()
    await session.refresh(held)
    assert held.live_at == MADE_LIVE


async def test_make_live_with_a_malformed_id_is_422(free_client):
    r = await free_client.put("/me/follows/person/not-a-number/live")

    assert r.status_code == 422
    assert r.json()["detail"] == "invalid_entity_id"


@pytest.mark.parametrize("entitled_until", [None, ENTITLED_UNTIL], ids=["free", "entitled"])
async def test_an_unverified_account_cannot_make_a_follow_live(session, make_user, entitled_until):
    user = await make_user(email="unverified@example.com", entitled_until=entitled_until)
    await _add_people(session, [1])
    await _hold_follows_made_live_in_turn(session, user, [1])

    async with await _build_authed_client(session, user) as c:
        r = await c.put("/me/follows/person/1/live")

    assert r.status_code == 403
    assert r.json()["detail"] == "verification_required"
    held = await session.get(Follow, (user.id, "person", "1"), populate_existing=True)
    assert held is not None and held.live_at == MADE_LIVE


async def test_make_live_requires_the_csrf_header(free_client, session):
    await _add_people(session, [1])
    await _hold_follows_made_live_in_turn(session, free_client.user, [1])
    del free_client.headers["X-CSRF-Token"]

    r = await free_client.put("/me/follows/person/1/live")

    assert r.status_code == 403
    assert r.json()["detail"] == "csrf_invalid"
    held = await session.get(Follow, (free_client.user.id, "person", "1"), populate_existing=True)
    assert held is not None and held.live_at == MADE_LIVE


async def test_unfollowing_a_live_follow_makes_the_latest_dormant_one_live(free_client, session):
    await _add_people(session, range(1, 8))
    await _hold_follows_made_live_in_turn(session, free_client.user, range(1, 8))

    assert (await free_client.delete("/me/follows/person/7")).status_code == 204

    live, dormant, body = await _listed(free_client)
    # 2 was made live after 1, so it is the one that comes back; nothing was written for it.
    assert (live, dormant) == ([2, 3, 4, 5, 6], [1])
    assert body["next_dormant"] == _person(2)


async def test_the_single_row_routes_say_whether_the_follow_is_live(free_client, session):
    """A repeat follow and the no-op PATCH answer a `FollowOut` too, and the client reconciles
    its cache from it: a dormant follow must not come back live from a button."""
    await _add_people(session, range(1, 8))
    await _hold_follows_made_live_in_turn(session, free_client.user, range(1, 8))

    dormant = await _follow_person(free_client, 1)
    live = await _follow_person(free_client, 7)
    patched = await free_client.patch("/me/follows/person/2")

    assert (dormant.status_code, live.status_code, patched.status_code) == (200, 200, 200)
    assert dormant.json()["live"] is False
    assert at(dormant.json()["live_at"]) == MADE_LIVE
    assert live.json()["live"] is True
    assert patched.json()["live"] is False


async def test_a_new_follow_answers_live(free_client, session):
    await _add_people(session, [1])

    r = await _follow_person(free_client, 1)

    assert r.status_code == 201
    assert r.json()["live"] is True
    assert at(r.json()["live_at"]) == at(r.json()["created_at"])


# --- following -----------------------------------------------------------------------------


async def test_follow_a_person_and_list_it(entitled_client, session):
    from upmovies.catalog.models import Person

    session.add(Person(id=287, name="Brad Pitt"))
    await session.commit()

    r = await entitled_client.post(
        "/me/follows", json={"entity_type": "person", "entity_id": "287"}
    )
    assert r.status_code == 201
    body = r.json()
    assert body["entity_type"] == "person"
    assert body["entity_id"] == "287"
    assert body["source"] == "manual"

    r = await entitled_client.get("/me/follows")
    assert r.status_code == 200
    assert [(f["entity_type"], f["entity_id"]) for f in r.json()["items"]] == [("person", "287")]


async def test_following_twice_returns_the_existing_row(entitled_client, session):
    from upmovies.catalog.models import Person

    session.add(Person(id=287, name="Brad Pitt"))
    await session.commit()

    first = await entitled_client.post(
        "/me/follows", json={"entity_type": "person", "entity_id": "287"}
    )
    again = await entitled_client.post(
        "/me/follows", json={"entity_type": "person", "entity_id": "287"}
    )
    assert (first.status_code, again.status_code) == (201, 200)
    assert again.json() == first.json()

    r = await entitled_client.get("/me/follows")
    assert len(r.json()["items"]) == 1


async def test_entity_id_is_normalised_so_one_entity_cannot_be_followed_twice(
    entitled_client, session
):
    from upmovies.catalog.models import Person

    session.add(Person(id=287, name="Brad Pitt"))
    await session.commit()

    await entitled_client.post("/me/follows", json={"entity_type": "person", "entity_id": "287"})
    r = await entitled_client.post(
        "/me/follows", json={"entity_type": "person", "entity_id": "0287"}
    )
    assert r.status_code == 200
    assert r.json()["entity_id"] == "287"


async def test_following_an_entity_the_catalog_does_not_hold_is_404(entitled_client):
    r = await entitled_client.post("/me/follows", json={"entity_type": "person", "entity_id": "1"})
    assert r.status_code == 404
    assert r.json()["detail"] == "entity_not_found"

    r = await entitled_client.get("/me/follows")
    assert r.json()["items"] == []


async def test_every_entity_type_resolves_against_its_catalog_table(entitled_client, session, film):
    from upmovies.catalog.models import Collection, Person, ProductionCompany

    session.add(Person(id=287, name="Brad Pitt"))
    session.add(ProductionCompany(id=508, name="Regency"))
    session.add(Collection(id=10, name="Fight Club Collection"))
    await session.commit()

    for entity_type, entity_id in [
        ("person", "287"),
        ("company", "508"),
        ("franchise", "10"),
        ("title", str(film.id)),
    ]:
        r = await entitled_client.post(
            "/me/follows", json={"entity_type": entity_type, "entity_id": entity_id}
        )
        assert r.status_code == 201, (entity_type, r.json())
        assert r.json()["entity_id"] == entity_id

    r = await entitled_client.get("/me/follows")
    assert {(f["entity_type"], f["entity_id"]) for f in r.json()["items"]} == {
        ("person", "287"),
        ("company", "508"),
        ("franchise", "10"),
        ("title", str(film.id)),
    }


@pytest.mark.parametrize(
    "payload",
    [
        {"entity_type": "person", "entity_id": "abc"},
        {"entity_type": "person", "entity_id": "0"},
        {"entity_type": "person", "entity_id": "-4"},
        {"entity_type": "title", "entity_id": "287"},
        {"entity_type": "actor", "entity_id": "287"},
        {"entity_type": "person"},
    ],
)
async def test_an_id_of_the_wrong_shape_for_its_type_is_422(entitled_client, payload):
    r = await entitled_client.post("/me/follows", json=payload)
    assert r.status_code == 422


async def test_a_user_sees_only_their_own_follows(entitled_client, make_user, session):
    from upmovies.app.models import Follow
    from upmovies.catalog.models import Person

    session.add(Person(id=287, name="Brad Pitt"))
    other = await make_user(email="other@example.com")
    session.add(Follow(user_id=other.id, entity_type="person", entity_id="287", source="manual"))
    await session.commit()

    r = await entitled_client.get("/me/follows")
    assert r.json()["items"] == []


# --- unfollowing ---------------------------------------------------------------------------


async def test_unfollow_removes_the_row(entitled_client, session):
    from upmovies.catalog.models import Person

    session.add(Person(id=287, name="Brad Pitt"))
    await session.commit()
    await entitled_client.post("/me/follows", json={"entity_type": "person", "entity_id": "287"})

    r = await entitled_client.delete("/me/follows/person/287")
    assert r.status_code == 204

    r = await entitled_client.get("/me/follows")
    assert r.json()["items"] == []


async def test_unfollow_of_something_not_followed_is_404(entitled_client):
    r = await entitled_client.delete("/me/follows/person/287")
    assert r.status_code == 404
    assert r.json()["detail"] == "follow_not_found"


async def test_unfollow_normalises_the_id_like_follow_does(entitled_client, session):
    from upmovies.catalog.models import Person

    session.add(Person(id=287, name="Brad Pitt"))
    await session.commit()
    await entitled_client.post("/me/follows", json={"entity_type": "person", "entity_id": "287"})

    r = await entitled_client.delete("/me/follows/person/0287")
    assert r.status_code == 204


async def test_unfollow_with_a_malformed_id_is_422(entitled_client):
    r = await entitled_client.delete("/me/follows/title/not-a-uuid")
    assert r.status_code == 422
    r = await entitled_client.delete("/me/follows/actor/1")
    assert r.status_code == 422


async def test_unfollow_leaves_another_users_follow_alone(entitled_client, make_user, session):
    from sqlalchemy import select

    from upmovies.app.models import Follow
    from upmovies.catalog.models import Person

    session.add(Person(id=287, name="Brad Pitt"))
    other = await make_user(email="other@example.com")
    session.add(Follow(user_id=other.id, entity_type="person", entity_id="287", source="manual"))
    await session.commit()

    r = await entitled_client.delete("/me/follows/person/287")
    assert r.status_code == 404
    remaining = (await session.execute(select(Follow))).scalars().all()
    assert [f.user_id for f in remaining] == [other.id]


# --- CSRF ----------------------------------------------------------------------------------


@pytest.mark.parametrize("method", ["POST", "DELETE"])
async def test_writes_require_the_csrf_header(entitled_client, method):
    del entitled_client.headers["X-CSRF-Token"]
    path = "/me/follows/person/287" if method == "DELETE" else "/me/follows"
    r = await entitled_client.request(
        method,
        path,
        json={"entity_type": "person", "entity_id": "287"} if method == "POST" else None,
    )
    assert r.status_code == 403
    assert r.json()["detail"] == "csrf_invalid"


async def test_list_does_not_require_csrf_header(entitled_client):
    del entitled_client.headers["X-CSRF-Token"]
    r = await entitled_client.get("/me/follows")
    assert r.status_code == 200


# --- headline_release on title rows (EF-14, EF-15) ------------------------------------------


async def test_a_title_row_carries_the_films_headline_release(entitled_client, session):
    """EF-14: the follows page shows a followed film's date, from the one batch query every
    film row on this site reads (`catalog.headline_release`). The row that used to carry it was
    the watchlist's; this is where it lives now."""
    from datetime import UTC, date, datetime

    from upmovies.catalog.models import FilmReleaseDate

    film = await add_film(session, tmdb_id=560, release_date=date(2099, 1, 1))
    session.add(
        FilmReleaseDate(
            film_id=film.id,
            iso_3166_1="US",
            release_type=3,
            release_date=datetime(2099, 3, 4, tzinfo=UTC),
        )
    )
    await session.commit()

    await entitled_client.post(
        "/me/follows", json={"entity_type": "title", "entity_id": str(film.id)}
    )

    rows = (await entitled_client.get("/me/follows")).json()["items"]
    assert [r["headline_release"] for r in rows] == [
        {"date": "2099-03-04", "kind": "upcoming", "country": "US", "bucket": "wide"}
    ]


async def test_the_follow_button_answers_with_the_same_date_the_list_does(entitled_client, session):
    """One row, one truth. The film page follows through this route and reconciles its cache
    from the response (NEU-1405), so a write that answered `null` while `GET /me/follows`
    answered with a real date would render "No date yet" on the film the user just followed."""
    from datetime import UTC, date, datetime

    from upmovies.catalog.models import FilmReleaseDate

    film = await add_film(session, tmdb_id=562, release_date=date(2099, 1, 1))
    session.add(
        FilmReleaseDate(
            film_id=film.id,
            iso_3166_1="US",
            release_type=3,
            release_date=datetime(2099, 3, 4, tzinfo=UTC),
        )
    )
    await session.commit()

    written = await entitled_client.post(
        "/me/follows", json={"entity_type": "title", "entity_id": str(film.id)}
    )
    assert written.status_code == 201

    listed = (await entitled_client.get("/me/follows")).json()["items"]
    assert written.json()["headline_release"] == listed[0]["headline_release"]
    assert written.json()["headline_release"]["date"] == "2099-03-04"


async def test_a_title_row_with_no_displayable_date_carries_null(entitled_client, session):
    """The absence is a null, not a missing key: a film with no displayable release row and no
    primary date has no headline release, and the page renders "No date yet"."""
    film = await add_film(session, tmdb_id=561, release_date=None)
    await session.commit()

    await entitled_client.post(
        "/me/follows", json={"entity_type": "title", "entity_id": str(film.id)}
    )

    rows = (await entitled_client.get("/me/follows")).json()["items"]
    assert [r["headline_release"] for r in rows] == [None]


@pytest.mark.parametrize(
    ("entity_type", "entity_id"),
    [("person", "525"), ("company", "711"), ("franchise", "10")],
)
async def test_an_entity_row_carries_no_headline_release(
    entitled_client, session, entity_type, entity_id
):
    """EF-14: only a film has a date worth leading with. Answering a person row with, say, the
    next release they are credited on would be the indirect reach this project has just taken
    away, smuggled back in as a column."""
    from upmovies.catalog.models import Collection, Person, ProductionCompany

    session.add_all(
        [
            Person(id=525, name="Christopher Nolan"),
            ProductionCompany(id=711, name="A Studio"),
            Collection(id=10, name="A Franchise"),
        ]
    )
    await session.commit()

    await entitled_client.post(
        "/me/follows", json={"entity_type": entity_type, "entity_id": entity_id}
    )

    rows = (await entitled_client.get("/me/follows")).json()["items"]
    assert [r["headline_release"] for r in rows] == [None]


async def test_following_a_director_puts_no_film_on_the_list(entitled_client, session):
    """EF-14 and EF-3, the cutover, from the route the frontend actually reads. A person follow
    is one row naming a person — it does not put that person's films anywhere, and there is no
    longer an endpoint that would list them."""
    from datetime import date

    from upmovies.catalog.models import FilmCredit, Person

    film = await add_film(session, tmdb_id=551, release_date=date(2099, 1, 1))
    session.add(Person(id=525, name="Christopher Nolan"))
    await session.flush()
    session.add(
        FilmCredit(
            credit_id="c-551-525",
            film_id=film.id,
            person_id=525,
            credit_type="crew",
            job="Director",
            department="Directing",
        )
    )
    await session.commit()

    r = await entitled_client.post(
        "/me/follows", json={"entity_type": "person", "entity_id": "525"}
    )
    assert r.status_code == 201

    rows = (await entitled_client.get("/me/follows")).json()["items"]
    assert [(r["entity_type"], r["entity_id"]) for r in rows] == [("person", "525")]


@pytest.mark.parametrize("path", ["/me/watchlist", "/me/watchlist/"])
async def test_the_watchlist_routes_are_gone(entitled_client, path):
    """EF-14: `GET`, `POST` and `DELETE /me/watchlist` are removed outright, not left answering
    an empty list — a client still calling them should find out, and the M3 frontend ticket is
    what stops calling them."""
    assert (await entitled_client.get(path)).status_code == 404
    assert (await entitled_client.post(path, json={"film_id": str(uuid4())})).status_code == 404


async def test_the_watchlist_delete_route_is_gone(entitled_client):
    assert (await entitled_client.delete(f"/me/watchlist/{uuid4()}")).status_code == 404


@pytest.mark.parametrize("entity_type", ["person", "company", "franchise", "title"])
async def test_a_coverage_in_the_body_is_ignored_not_refused(entitled_client, session, entity_type):
    """The M2→M3 contract (EF-1, spec §6). The backend drops the tier a deploy before the
    frontend stops sending it, so `coverage` has to be dropped silently: 422-ing it — which is
    what D-1414.6 did for the three non-person types, and what the DTO did for a bad value —
    would break every follow button in the live client for the length of the gap.

    All four types, because the old rule was *type-dependent* and this one is not: `person`
    accepted the field and the other three refused it, so a check surviving on either side
    would show up here."""
    from upmovies.catalog.models import Collection, Person, ProductionCompany

    film = await add_film(session, tmdb_id=560)
    session.add_all([Person(id=620, name="A Person"), ProductionCompany(id=620, name="A Studio")])
    session.add(Collection(id=620, name="A Franchise"))
    await session.commit()
    entity_id = {
        "person": "620",
        "company": "620",
        "franchise": "620",
        "title": str(film.id),
    }[entity_type]

    r = await entitled_client.post(
        "/me/follows",
        json={"entity_type": entity_type, "entity_id": entity_id, "coverage": "major"},
    )
    assert r.status_code == 201
    assert "coverage" not in r.json()

    # And a value the old CHECK never admitted is ignored on the same terms — the field is not
    # declared, so there is nothing left to validate it against.
    r = await entitled_client.post(
        "/me/follows",
        json={"entity_type": entity_type, "entity_id": entity_id, "coverage": "everything"},
    )
    assert r.status_code == 200


async def test_patching_a_follow_is_a_200_no_op(entitled_client, session):
    """A binary follow has nothing to PATCH (EF-1). The route outlives its purpose only
    because the live frontend still calls it across the M2→M3 gap, so it answers 200 with the
    row unchanged rather than 404-ing or 405-ing a control the user is about to lose.

    Any body at all, including none: the request model is gone with the field it carried."""
    from upmovies.catalog.models import Person

    session.add(Person(id=630, name="A Writer"))
    await session.commit()
    created = await entitled_client.post(
        "/me/follows", json={"entity_type": "person", "entity_id": "630"}
    )
    assert created.status_code == 201

    for body in ({"coverage": "major"}, {"coverage": None}, {}):
        r = await entitled_client.patch("/me/follows/person/630", json=body)
        assert r.status_code == 200
        assert r.json() == created.json()


@pytest.mark.parametrize("entity_type", ["company", "franchise", "title"])
async def test_patching_a_non_person_follow_is_no_longer_422(entitled_client, session, entity_type):
    """`coverage_not_applicable` (D-1414.6) is gone with the tier it guarded. These three used
    to be refused outright; now they 404 like any other follow that does not exist, which is
    the only thing left for the route to be wrong about."""
    entity_id = {"company": "1", "franchise": "1", "title": str(film_uuid())}[entity_type]
    r = await entitled_client.patch(f"/me/follows/{entity_type}/{entity_id}", json={})
    assert r.status_code == 404
    assert r.json()["detail"] == "follow_not_found"


async def test_patching_a_follow_that_does_not_exist_is_404(entitled_client):
    r = await entitled_client.patch("/me/follows/person/999", json={})
    assert r.status_code == 404
    assert r.json()["detail"] == "follow_not_found"


async def test_patching_a_malformed_entity_id_is_422(entitled_client):
    """The one refusal the route keeps: the id is a path parameter, not a body field, and a
    non-numeric person id is a request that cannot name a row."""
    r = await entitled_client.patch("/me/follows/person/nm0000233", json={})
    assert r.status_code == 422
    assert r.json()["detail"] == "invalid_entity_id"


async def test_patching_a_follow_requires_the_csrf_header(entitled_client, session):
    """A no-op behind CSRF on purpose: the guard belongs to the *method*, and a route that
    dropped it while it happened to write nothing would be a hole the day it writes again."""
    from upmovies.catalog.models import Person

    session.add(Person(id=491, name="A Fourth Writer"))
    await session.commit()
    await entitled_client.post("/me/follows", json={"entity_type": "person", "entity_id": "491"})

    del entitled_client.headers["X-CSRF-Token"]
    r = await entitled_client.patch("/me/follows/person/491", json={})
    assert r.status_code == 403
    assert r.json()["detail"] == "csrf_invalid"


# --- entity names on the list (NEU-1396) ---------------------------------------------------


async def test_every_entity_type_carries_its_name_and_image(entitled_client, session, film):
    """One name column per type (D-10's four entities), each from its own catalog table."""
    from upmovies.catalog.models import Collection, Person, ProductionCompany

    session.add(Person(id=287, name="Brad Pitt", profile_path="/pitt.jpg"))
    session.add(ProductionCompany(id=508, name="Regency", logo_path="/regency.png"))
    session.add(Collection(id=10, name="Fight Club Collection", poster_path="/fc.jpg"))
    film.poster_path = "/film.jpg"
    await session.commit()

    for entity_type, entity_id in [
        ("person", "287"),
        ("company", "508"),
        ("franchise", "10"),
        ("title", str(film.id)),
    ]:
        r = await entitled_client.post(
            "/me/follows", json={"entity_type": entity_type, "entity_id": entity_id}
        )
        assert r.status_code == 201, (entity_type, r.json())

    r = await entitled_client.get("/me/follows")
    assert {(f["entity_type"], f["name"], f["image_path"]) for f in r.json()["items"]} == {
        ("person", "Brad Pitt", "/pitt.jpg"),
        ("company", "Regency", "/regency.png"),
        ("franchise", "Fight Club Collection", "/fc.jpg"),
        ("title", film.title, "/film.jpg"),
    }


async def test_a_follow_the_catalog_cannot_resolve_is_listed_with_nulls(entitled_client, session):
    """The row survives with `name: null` rather than being filtered out or 500ing.

    A follow can outlive the entity it names — a person purged from TMDB, a row written before a
    backfill — and D-40 says nothing here deletes user graph rows. Dropping the unjoinable rows
    is the obvious wrong implementation: it would hide a follow the user can still see the
    effects of, and it would quietly break the restore-after-revocation guarantee."""
    from sqlalchemy import select

    from upmovies.app.models import Follow
    from upmovies.catalog.models import Person

    session.add(Person(id=287, name="Brad Pitt", profile_path="/pitt.jpg"))
    await session.commit()

    await entitled_client.post("/me/follows", json={"entity_type": "person", "entity_id": "287"})

    # A follow of an entity the catalog has never held, written straight to the table: the route
    # refuses to create one (404), which is exactly why it has to be forged here.
    followed = (await session.execute(select(Follow))).scalars().first()
    assert followed is not None
    session.add(
        Follow(
            user_id=followed.user_id,
            entity_type="person",
            entity_id="999999",
            source="letterboxd_import",
        )
    )
    await session.commit()

    r = await entitled_client.get("/me/follows")
    assert r.status_code == 200
    items = {f["entity_id"]: f for f in r.json()["items"]}
    assert set(items) == {"287", "999999"}
    assert (items["999999"]["name"], items["999999"]["image_path"]) == (None, None)
    assert items["287"]["name"] == "Brad Pitt"


async def test_a_malformed_entity_id_does_not_break_the_list(entitled_client, session):
    """Belt and braces, like the shape guards in `app/follow_queries.py`: `normalise_entity_id`
    keeps these out of the table, but the importers (D-15, D-16) call the service directly, and
    one bad row must degrade to a null name rather than abort the whole statement."""
    from sqlalchemy import select

    from upmovies.app.models import Follow
    from upmovies.catalog.models import Person

    session.add(Person(id=287, name="Brad Pitt"))
    await session.commit()
    await entitled_client.post("/me/follows", json={"entity_type": "person", "entity_id": "287"})

    followed = (await session.execute(select(Follow))).scalars().first()
    assert followed is not None
    session.add(
        Follow(
            user_id=followed.user_id,
            entity_type="person",
            entity_id="not-a-number",
            source="letterboxd_import",
        )
    )
    session.add(
        Follow(
            user_id=followed.user_id,
            entity_type="title",
            entity_id="not-a-uuid",
            source="letterboxd_import",
        )
    )
    await session.commit()

    r = await entitled_client.get("/me/follows")
    assert r.status_code == 200
    items = {f["entity_id"]: f for f in r.json()["items"]}
    assert items["not-a-number"]["name"] is None
    assert items["not-a-uuid"]["name"] is None
    assert items["287"]["name"] == "Brad Pitt"


async def test_creating_a_follow_answers_with_the_name(entitled_client, session):
    """`FollowOut` is the POST's response too, so a follow button can label its new row without
    a second request — and the idempotent second POST answers identically."""
    from upmovies.catalog.models import Person

    session.add(Person(id=287, name="Brad Pitt", profile_path="/pitt.jpg"))
    await session.commit()

    first = await entitled_client.post(
        "/me/follows", json={"entity_type": "person", "entity_id": "287"}
    )
    assert first.status_code == 201
    assert (first.json()["name"], first.json()["image_path"]) == ("Brad Pitt", "/pitt.jpg")

    again = await entitled_client.post(
        "/me/follows", json={"entity_type": "person", "entity_id": "287"}
    )
    assert again.status_code == 200
    assert again.json() == first.json()


async def test_an_out_of_range_entity_id_does_not_break_the_list(entitled_client, session):
    """A TMDB id past int32 is the one malformed shape that is *syntactically* fine: it passes
    `normalise_entity_id`'s positive-integer check and `int()` parses it, so the guard that
    catches `"not-a-number"` lets it through — and the catalog's keys are `Integer`. Before this
    was bounded, such a row aborted the whole statement in the driver, taking every other follow
    on the list down with it."""
    from sqlalchemy import select

    from upmovies.app.models import Follow
    from upmovies.catalog.models import Person

    session.add(Person(id=287, name="Brad Pitt"))
    await session.commit()
    await entitled_client.post("/me/follows", json={"entity_type": "person", "entity_id": "287"})

    followed = (await session.execute(select(Follow))).scalars().first()
    assert followed is not None
    session.add(
        Follow(
            user_id=followed.user_id,
            entity_type="person",
            entity_id="9999999999",
            source="letterboxd_import",
        )
    )
    await session.commit()

    r = await entitled_client.get("/me/follows")
    assert r.status_code == 200
    items = {f["entity_id"]: f for f in r.json()["items"]}
    assert items["9999999999"]["name"] is None
    assert items["287"]["name"] == "Brad Pitt"


async def test_two_spellings_of_one_id_both_get_the_name(entitled_client, session):
    """`normalise_entity_id` keeps the second spelling out of the table, but the importers write
    through the service, so both can be present. Labelling one and nulling the other would be
    the worse failure — it looks like the catalog is missing the entity."""
    from sqlalchemy import select

    from upmovies.app.models import Follow
    from upmovies.catalog.models import Person

    session.add(Person(id=287, name="Brad Pitt"))
    await session.commit()
    await entitled_client.post("/me/follows", json={"entity_type": "person", "entity_id": "287"})

    followed = (await session.execute(select(Follow))).scalars().first()
    assert followed is not None
    session.add(
        Follow(
            user_id=followed.user_id,
            entity_type="person",
            entity_id="0287",
            source="letterboxd_import",
        )
    )
    await session.commit()

    r = await entitled_client.get("/me/follows")
    items = {f["entity_id"]: f for f in r.json()["items"]}
    assert set(items) == {"287", "0287"}
    assert items["287"]["name"] == "Brad Pitt"
    assert items["0287"]["name"] == "Brad Pitt"


async def test_a_title_follow_of_a_film_the_catalog_lost_is_listed_with_nulls(
    entitled_client, session, film
):
    """The UUID branch of the same guarantee: well-formed id, no such row."""
    from uuid import uuid4

    from sqlalchemy import select

    from upmovies.app.models import Follow

    await entitled_client.post(
        "/me/follows", json={"entity_type": "title", "entity_id": str(film.id)}
    )

    followed = (await session.execute(select(Follow))).scalars().first()
    assert followed is not None
    missing = str(uuid4())
    session.add(
        Follow(
            user_id=followed.user_id,
            entity_type="title",
            entity_id=missing,
            source="letterboxd_import",
        )
    )
    await session.commit()

    r = await entitled_client.get("/me/follows")
    assert r.status_code == 200
    items = {f["entity_id"]: f for f in r.json()["items"]}
    assert set(items) == {str(film.id), missing}
    assert (items[missing]["name"], items[missing]["image_path"]) == (None, None)
    assert items[str(film.id)]["name"] == film.title


# --- last_activity_at, every type (EF-15) ---------------------------------------------------

OLD = datetime(2026, 9, 1, 12, tzinfo=UTC)
NEW = datetime(2026, 9, 18, 9, tzinfo=UTC)
"""Two instants a fixture can card between, far enough apart to read in an assertion."""


def at(value: str | None) -> datetime | None:
    """A response timestamp as a `datetime`. Pydantic renders UTC as `…Z` and `isoformat()`
    writes `…+00:00`; comparing the parsed instants keeps the assertions about the date rather
    than about the spelling."""
    return None if value is None else datetime.fromisoformat(value)


async def _row(entitled_client, entity_type: str, entity_id: str) -> dict:
    """Follow one entity and read back its row from the list route."""
    written = await entitled_client.post(
        "/me/follows", json={"entity_type": entity_type, "entity_id": entity_id}
    )
    assert written.status_code in (200, 201), written.text
    rows = (await entitled_client.get("/me/follows")).json()["items"]
    return next(r for r in rows if (r["entity_type"], r["entity_id"]) == (entity_type, entity_id))


async def test_a_title_row_dates_to_the_newest_beat_on_its_film(
    entitled_client, make_film, add_event
):
    """A title follow delivers *every* published beat on its film (EF-3), so its activity is
    the film's own newest card whatever kind it is — the trailer here, not the casting."""
    film = await make_film(slug="dune", title="Dune")
    await add_event(film=film, event_type="casting", created_at=OLD)
    await add_event(film=film, event_type="trailer", created_at=NEW)

    row = await _row(entitled_client, "title", str(film.id))
    assert at(row["last_activity_at"]) == NEW


async def test_a_person_row_dates_to_its_own_card_and_not_the_films_other_beats(
    entitled_client, session, make_film, make_person, add_event
):
    """The cutover, read off the follows page (EF-3): a person follow reaches the attachment
    and nothing else about the film. The *newer* trailer is the control — it must not become a
    followed director's "last activity", because it is not something they would ever be told
    about."""
    from upmovies.news.subject_key import normalize_name

    await make_person(id=525, name="Céline Sciamma")
    film = await make_film(slug="portrait", title="Portrait")
    await add_event(
        film=film,
        event_type="casting",
        created_at=OLD,
        subject_key=[normalize_name("Céline Sciamma")],
    )
    await add_event(film=film, event_type="trailer", created_at=NEW)

    row = await _row(entitled_client, "person", "525")
    assert at(row["last_activity_at"]) == OLD


@pytest.mark.parametrize(
    ("entity_type", "entity_id", "event_type", "token"),
    [
        pytest.param("company", "711", "company_attached", "company:711", id="studio"),
        pytest.param("franchise", "10", "collection_attached", "collection:10", id="franchise"),
    ],
)
async def test_an_organisation_row_dates_to_its_own_attachment_card(
    entitled_client, session, make_film, add_event, entity_type, entity_id, event_type, token
):
    """The token-matched branches, from the route. Same control as the person case: the newer
    beat on the same film is not this follow's activity."""
    from upmovies.catalog.models import Collection, ProductionCompany

    session.add_all([ProductionCompany(id=711, name="A Studio"), Collection(id=10, name="A Saga")])
    await session.commit()

    film = await make_film(slug="theirs", title="Theirs")
    await add_event(film=film, event_type=event_type, created_at=OLD, subject_key=[token])
    await add_event(film=film, event_type="release_date", created_at=NEW)

    row = await _row(entitled_client, entity_type, entity_id)
    assert at(row["last_activity_at"]) == OLD


@pytest.mark.parametrize(
    ("entity_type", "entity_id"),
    [("title", None), ("person", "525"), ("company", "711"), ("franchise", "10")],
)
async def test_a_follow_that_has_delivered_nothing_dates_to_null(
    entitled_client, session, make_film, entity_type, entity_id
):
    """**Null is "nothing yet", not "unknown"** (`FollowOut`). A follow taken out this morning
    on a film the site has never carded is the common case, not an edge one, and the page sorts
    it to the bottom rather than treating it as missing data."""
    from upmovies.catalog.models import Collection, Person, ProductionCompany

    session.add_all(
        [
            Person(id=525, name="Céline Sciamma"),
            ProductionCompany(id=711, name="A Studio"),
            Collection(id=10, name="A Saga"),
        ]
    )
    await session.commit()
    if entity_id is None:
        entity_id = str((await make_film(slug="silent", title="Silent")).id)

    row = await _row(entitled_client, entity_type, entity_id)
    assert row["last_activity_at"] is None


async def test_a_card_the_feed_hides_is_not_activity(entitled_client, make_film, add_event):
    """The date has to be a card the user can actually open, so it reads the same visibility
    terms the feed does (`feed_visible`). An `other` card is hidden from every surface
    (`HIDDEN_EVENT_TYPES`) — dating a follow to one would point at nothing."""
    film = await make_film(slug="quiet", title="Quiet")
    await add_event(film=film, event_type="casting", created_at=OLD)
    await add_event(film=film, event_type="other", created_at=NEW)

    row = await _row(entitled_client, "title", str(film.id))
    assert at(row["last_activity_at"]) == OLD


@pytest.mark.parametrize(
    ("event_type", "token"),
    [("company_removed", "company:711"), ("collection_attached", "collection:10")],
)
async def test_a_follower_only_card_is_not_a_title_rows_activity(
    entitled_client, session, make_film, add_event, event_type, token
):
    """NEU-3066, D-2: a follower-only card never reaches the film's follower, so it cannot date
    their title row — the casting does. The same card still dates the studio's or franchise's
    own row (`test_an_organisation_row_dates_to_its_own_attachment_card`)."""
    film = await make_film(slug="quiet", title="Quiet")
    await add_event(film=film, event_type="casting", created_at=OLD)
    await add_event(film=film, event_type=event_type, created_at=NEW, subject_key=[token])

    row = await _row(entitled_client, "title", str(film.id))
    assert at(row["last_activity_at"]) == OLD


async def test_a_release_date_for_another_market_is_not_activity(
    entitled_client, make_film, add_event
):
    """The third term of `feed_visible`: `region_visible()`. A release-date card for a market
    this film's readers are not in never reaches the feed, so it cannot be what dated the
    follow — the page would offer a date pointing at a card the user cannot find."""
    film = await make_film(slug="local", title="Local", origin_country=["US"])
    await add_event(film=film, event_type="casting", created_at=OLD)
    await add_event(film=film, event_type="release_date", region="FR", created_at=NEW)

    row = await _row(entitled_client, "title", str(film.id))
    assert at(row["last_activity_at"]) == OLD


async def test_a_film_with_no_slug_is_not_activity(entitled_client, session, add_event):
    """The other half of the same rule: a film with no slug has no page, so its cards have no
    URL to send the reader to. `catalog.film.slug` is nullable and backfilled, so this is a
    real state rather than a hypothetical one."""
    film = await add_film(session, tmdb_id=9001, slug=None)
    await session.commit()
    await add_event(film=film, event_type="casting", created_at=NEW)

    row = await _row(entitled_client, "title", str(film.id))
    assert row["last_activity_at"] is None


async def test_the_follow_button_answers_with_the_same_activity_the_list_does(
    entitled_client, make_film, add_event
):
    """One row, one truth, the same contract `headline_release` has: the film page reconciles
    its cache from the write response (NEU-1405), so a POST that answered `null` while the list
    answered with a real date would sort the row the user just created to the bottom until the
    next fetch."""
    film = await make_film(slug="heat", title="Heat")
    await add_event(film=film, event_type="casting", created_at=NEW)

    written = await entitled_client.post(
        "/me/follows", json={"entity_type": "title", "entity_id": str(film.id)}
    )
    listed = (await entitled_client.get("/me/follows")).json()["items"]
    assert written.json()["last_activity_at"] == listed[0]["last_activity_at"]
    assert at(written.json()["last_activity_at"]) == NEW


async def test_one_statement_dates_every_row(entitled_client, make_film, add_event, monkeypatch):
    """**Not N+1** (this ticket). The column is a sort key, so the page needs it for every row
    before it can draw the first one; a query per follow would be a round trip per row on a page
    an imported library fills with hundreds.

    Asserted by counting how many times the list route reaches the activity builder, because
    `_last_activity` executes exactly what it is handed, once: one builder call is one statement
    for the whole page however many follows it covers."""
    from upmovies.app.services import follow_service

    films = [await make_film(slug=f"f{i}", title=f"F{i}") for i in range(3)]
    for film in films:
        await add_event(film=film, event_type="casting", created_at=OLD)
        await entitled_client.post(
            "/me/follows", json={"entity_type": "title", "entity_id": str(film.id)}
        )

    calls: list[dict] = []
    real = follow_service.follow_last_activity

    def spy(*args, **kwargs):
        calls.append(kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(follow_service, "follow_last_activity", spy)

    rows = (await entitled_client.get("/me/follows")).json()["items"]

    assert len(rows) == 3
    assert all(at(r["last_activity_at"]) == OLD for r in rows)
    assert len(calls) == 1, calls
    assert calls[0]["only"] is None, "the list route asks for every row at once, not row by row"


# --- the measured ceiling (NEU-1451) -------------------------------------------------------


async def _follow_people(session, user_id, count: int) -> None:
    from upmovies.app.models import Follow
    from upmovies.catalog.models import Person

    for i in range(count):
        session.add(Person(id=1000 + i, name=f"Person {i}"))
        session.add(
            Follow(user_id=user_id, entity_type="person", entity_id=str(1000 + i), source="manual")
        )
    await session.commit()


async def test_the_list_warns_once_past_the_follow_ceiling(
    entitled_client, session, caplog, monkeypatch
):
    """The route stays unpaginated by decision, so an account past the measured ceiling has to
    say so — otherwise the trigger that reopens the paging design is nobody's to notice. The
    constant is lowered rather than 2,001 rows inserted."""
    from upmovies.app.services import follow_service

    monkeypatch.setattr(follow_service, "FOLLOWS_WARN_THRESHOLD", 3)
    await _follow_people(session, entitled_client.user.id, 4)

    with caplog.at_level(logging.WARNING, logger=follow_service.__name__):
        r = await entitled_client.get("/me/follows")

    assert r.status_code == 200
    warnings = [rec for rec in caplog.records if rec.name == follow_service.__name__]
    assert len(warnings) == 1
    assert warnings[0].levelno == logging.WARNING
    assert str(entitled_client.user.id) in warnings[0].getMessage()
    assert "has 4 follows" in warnings[0].getMessage()


async def test_the_list_is_silent_at_the_follow_ceiling(
    entitled_client, session, caplog, monkeypatch
):
    from upmovies.app.services import follow_service

    monkeypatch.setattr(follow_service, "FOLLOWS_WARN_THRESHOLD", 3)
    await _follow_people(session, entitled_client.user.id, 3)

    with caplog.at_level(logging.WARNING, logger=follow_service.__name__):
        r = await entitled_client.get("/me/follows")

    assert r.status_code == 200
    assert [rec for rec in caplog.records if rec.name == follow_service.__name__] == []
