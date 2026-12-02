"""The admin feeds API (ADR-0032, AF-6 to AF-10). Outbound HTTP is respx; host resolution is
replaced by `_fake_dns`, so the URL check never touches the network."""

import ipaddress
from uuid import uuid4

import httpx
import pytest
import respx
from sqlalchemy import select

from tests.fixtures.news.sample_feeds import RSS_FEED
from upmovies.news import feed_service
from upmovies.news.models import Feed, Story

FEED_URL = "https://deadline.com/feed"
OTHER_URL = "https://variety.com/feed"
PUBLIC_IP = "93.184.216.34"
PRIVATE_HOST = "intranet.example"

EMPTY_FEED = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<rss version="2.0"><channel><title>Empty</title></channel></rss>\n'
)
HTML_PAGE = "<!doctype html><html><head><title>Home</title></head><body>Hi</body></html>"


@pytest.fixture(autouse=True)
def _fake_dns(monkeypatch):
    """IP literals resolve to themselves, `PRIVATE_HOST` to a private address, anything else
    to a public one."""

    async def resolve(host: str) -> list[str]:
        try:
            return [str(ipaddress.ip_address(host))]
        except ValueError:
            pass
        return ["10.0.0.5"] if host == PRIVATE_HOST else [PUBLIC_IP]

    monkeypatch.setattr(feed_service, "resolve_host", resolve)


def _xml(body: str, status: int = 200) -> httpx.Response:
    return httpx.Response(status, text=body, headers={"Content-Type": "application/xml"})


async def _feed(session, name="Deadline", url=FEED_URL, enabled=True) -> Feed:
    feed = Feed(name=name, url=url, enabled=enabled)
    session.add(feed)
    await session.commit()
    return feed


async def _story(session, feed: Feed, url="https://deadline.com/2026/story-1") -> Story:
    story = Story(source=feed.name, feed_id=feed.id, url=url, title="A story")
    session.add(story)
    await session.commit()
    return story


async def _reload(session, model, row_id):
    return await session.get(model, row_id, populate_existing=True)


# --- Auth and CSRF ----------------------------------------------------------------------------

_ROUTES = [
    ("GET", "/admin/feeds", None),
    ("POST", "/admin/feeds", {"name": "X", "url": FEED_URL}),
    ("PATCH", f"/admin/feeds/{uuid4()}", {"enabled": False}),
    ("DELETE", f"/admin/feeds/{uuid4()}", None),
]


@pytest.mark.parametrize(("method", "path", "body"), _ROUTES)
async def test_requires_a_session(client, method, path, body):
    r = await client.request(method, path, json=body)
    assert r.status_code == 401


@pytest.mark.parametrize(("method", "path", "body"), _ROUTES)
async def test_forbidden_for_non_admin(authed_client, method, path, body):
    r = await authed_client.request(method, path, json=body)
    assert r.status_code == 403


@pytest.mark.parametrize(("method", "path", "body"), _ROUTES[1:])
async def test_mutations_require_csrf(admin_authed_client, method, path, body):
    del admin_authed_client.headers["X-CSRF-Token"]
    r = await admin_authed_client.request(method, path, json=body)
    assert r.status_code == 403


# --- List -------------------------------------------------------------------------------------


async def test_list_orders_by_name_with_story_counts(admin_authed_client, session):
    variety = await _feed(session, name="Variety", url=OTHER_URL)
    deadline = await _feed(session)
    await _story(session, deadline)
    del admin_authed_client.headers["X-CSRF-Token"]  # a GET needs none

    r = await admin_authed_client.get("/admin/feeds")

    assert r.status_code == 200
    body = r.json()
    assert [(f["name"], f["story_count"]) for f in body] == [("Deadline", 1), ("Variety", 0)]
    assert body[1]["id"] == str(variety.id)
    assert set(body[0]) == {
        "id",
        "name",
        "url",
        "enabled",
        "last_fetched_at",
        "last_fetch_status",
        "last_fetch_error",
        "last_succeeded_at",
        "story_count",
        "created_at",
        "updated_at",
    }


# --- Create -----------------------------------------------------------------------------------


@respx.mock
async def test_create_checks_the_url_and_saves_an_enabled_feed(admin_authed_client, session):
    route = respx.get(FEED_URL).mock(return_value=_xml(RSS_FEED))

    r = await admin_authed_client.post(
        "/admin/feeds", json={"name": "  Deadline  ", "url": f" {FEED_URL} "}
    )

    assert r.status_code == 201
    body = r.json()
    assert (body["name"], body["url"], body["enabled"], body["story_count"]) == (
        "Deadline",
        FEED_URL,
        True,
        0,
    )
    assert body["last_fetched_at"] is None  # the check writes no health columns
    assert route.calls.last.request.headers["User-Agent"].startswith("UpcomingMoviesBot/")
    feed = await _reload(session, Feed, body["id"])
    assert feed is not None and feed.enabled


@respx.mock
@pytest.mark.parametrize(
    ("response", "reason"),
    [
        (httpx.Response(403), "HTTP 403"),
        (httpx.Response(200, text=HTML_PAGE, headers={"Content-Type": "text/html"}), "not a feed"),
        (_xml(EMPTY_FEED), "feed has no entries"),
        (httpx.ConnectTimeout("slow"), "timed out"),
    ],
)
async def test_create_refuses_a_url_that_fails_the_check(
    admin_authed_client, session, response, reason
):
    route = respx.get(FEED_URL)
    if isinstance(response, Exception):
        route.mock(side_effect=response)
    else:
        route.mock(return_value=response)

    r = await admin_authed_client.post("/admin/feeds", json={"name": "Deadline", "url": FEED_URL})

    assert r.status_code == 422
    assert r.json()["detail"] == {"code": "feed_check_failed", "reason": reason}
    assert (await session.execute(select(Feed))).first() is None


@respx.mock
async def test_create_follows_a_public_redirect(admin_authed_client):
    respx.get(FEED_URL).mock(
        return_value=httpx.Response(301, headers={"Location": "https://cdn.deadline.com/rss"})
    )
    respx.get("https://cdn.deadline.com/rss").mock(return_value=_xml(RSS_FEED))

    r = await admin_authed_client.post("/admin/feeds", json={"name": "Deadline", "url": FEED_URL})

    assert r.status_code == 201
    assert r.json()["url"] == FEED_URL


@respx.mock
@pytest.mark.parametrize(
    "url",
    ["http://deadline.com/feed", "https://127.0.0.1/feed", f"https://{PRIVATE_HOST}/feed"],
)
async def test_create_refuses_a_url_that_is_not_public_https(admin_authed_client, session, url):
    route = respx.route().mock(return_value=_xml(RSS_FEED))

    r = await admin_authed_client.post("/admin/feeds", json={"name": "Deadline", "url": url})

    assert r.status_code == 422
    assert r.json()["detail"] == "feed_url_invalid"
    assert not route.called
    assert (await session.execute(select(Feed))).first() is None


async def test_create_refuses_a_malformed_url(admin_authed_client):
    r = await admin_authed_client.post(
        "/admin/feeds", json={"name": "Deadline", "url": "https://deadline.com:99999/feed"}
    )
    assert (r.status_code, r.json()["detail"]) == (422, "feed_url_invalid")


@respx.mock
async def test_create_refuses_a_malformed_redirect(admin_authed_client):
    respx.get(FEED_URL).mock(return_value=httpx.Response(302, headers={"Location": "https://[bad"}))

    r = await admin_authed_client.post("/admin/feeds", json={"name": "Deadline", "url": FEED_URL})

    assert (r.status_code, r.json()["detail"]) == (422, "feed_url_invalid")


@respx.mock
async def test_create_refuses_a_redirect_to_a_private_address(admin_authed_client, session):
    respx.get(FEED_URL).mock(
        return_value=httpx.Response(302, headers={"Location": "https://10.1.2.3/feed"})
    )
    private = respx.get("https://10.1.2.3/feed").mock(return_value=_xml(RSS_FEED))

    r = await admin_authed_client.post("/admin/feeds", json={"name": "Deadline", "url": FEED_URL})

    assert r.status_code == 422
    assert r.json()["detail"] == "feed_url_invalid"
    assert not private.called
    assert (await session.execute(select(Feed))).first() is None


@respx.mock
async def test_create_gives_up_after_five_redirects(admin_authed_client):
    for hop in range(6):
        respx.get(f"https://deadline.com/hop{hop}").mock(
            return_value=httpx.Response(302, headers={"Location": f"/hop{hop + 1}"})
        )

    r = await admin_authed_client.post(
        "/admin/feeds", json={"name": "Deadline", "url": "https://deadline.com/hop0"}
    )

    assert r.status_code == 422
    assert r.json()["detail"] == {"code": "feed_check_failed", "reason": "too many redirects"}


@respx.mock
@pytest.mark.parametrize(
    ("body", "code"),
    [
        ({"name": "Deadline", "url": OTHER_URL}, "feed_name_taken"),
        ({"name": "Variety", "url": FEED_URL}, "feed_url_taken"),
    ],
)
async def test_create_refuses_a_duplicate(admin_authed_client, session, body, code):
    await _feed(session)
    route = respx.route().mock(return_value=_xml(RSS_FEED))

    r = await admin_authed_client.post("/admin/feeds", json=body)

    assert r.status_code == 409
    assert r.json()["detail"] == code
    assert not route.called


@pytest.mark.parametrize("name", ["   ", "x" * 81])
async def test_create_refuses_a_bad_name(admin_authed_client, name):
    r = await admin_authed_client.post("/admin/feeds", json={"name": name, "url": FEED_URL})
    assert r.status_code == 422


# --- Update -----------------------------------------------------------------------------------


@respx.mock
@pytest.mark.parametrize("body", [{"enabled": False}, {"name": "Deadline Hollywood"}])
async def test_rename_and_toggle_make_no_outbound_request(admin_authed_client, session, body):
    feed = await _feed(session)
    route = respx.route().mock(return_value=_xml(RSS_FEED))

    r = await admin_authed_client.patch(f"/admin/feeds/{feed.id}", json=body)

    assert r.status_code == 200
    assert not route.called
    assert all(r.json()[k] == v for k, v in body.items())


async def test_rename_rewrites_the_label_on_the_feeds_stories(admin_authed_client, session):
    feed = await _feed(session, name="The Wrap", url="https://thewrap.com/feed")
    story = await _story(session, feed, url="https://thewrap.com/a")
    other = await _story(session, await _feed(session), url="https://deadline.com/b")

    r = await admin_authed_client.patch(f"/admin/feeds/{feed.id}", json={"name": "TheWrap"})

    assert r.status_code == 200
    assert r.json()["story_count"] == 1
    assert (await _reload(session, Story, story.id)).source == "TheWrap"
    assert (await _reload(session, Story, other.id)).source == "Deadline"


@respx.mock
async def test_changing_the_url_runs_the_check(admin_authed_client, session):
    feed = await _feed(session)
    respx.get(OTHER_URL).mock(return_value=httpx.Response(403))

    r = await admin_authed_client.patch(f"/admin/feeds/{feed.id}", json={"url": OTHER_URL})

    assert r.status_code == 422
    assert r.json()["detail"] == {"code": "feed_check_failed", "reason": "HTTP 403"}
    assert (await _reload(session, Feed, feed.id)).url == FEED_URL

    respx.get(OTHER_URL).mock(return_value=_xml(RSS_FEED))
    r = await admin_authed_client.patch(f"/admin/feeds/{feed.id}", json={"url": OTHER_URL})

    assert r.status_code == 200
    assert (await _reload(session, Feed, feed.id)).url == OTHER_URL


@respx.mock
async def test_update_refuses_another_feeds_name_or_url(admin_authed_client, session):
    feed = await _feed(session)
    await _feed(session, name="Variety", url=OTHER_URL)
    route = respx.route().mock(return_value=_xml(RSS_FEED))

    by_name = await admin_authed_client.patch(f"/admin/feeds/{feed.id}", json={"name": "Variety"})
    by_url = await admin_authed_client.patch(f"/admin/feeds/{feed.id}", json={"url": OTHER_URL})

    assert (by_name.status_code, by_name.json()["detail"]) == (409, "feed_name_taken")
    assert (by_url.status_code, by_url.json()["detail"]) == (409, "feed_url_taken")
    assert not route.called


async def test_update_unknown_feed(admin_authed_client):
    r = await admin_authed_client.patch(f"/admin/feeds/{uuid4()}", json={"enabled": False})
    assert (r.status_code, r.json()["detail"]) == (404, "feed_not_found")


# --- Delete -----------------------------------------------------------------------------------


async def test_delete_refuses_a_feed_with_stories(admin_authed_client, session):
    feed = await _feed(session)
    await _story(session, feed)

    r = await admin_authed_client.delete(f"/admin/feeds/{feed.id}")

    assert (r.status_code, r.json()["detail"]) == (409, "feed_has_stories")
    assert await _reload(session, Feed, feed.id) is not None


async def test_delete_removes_an_empty_feed(admin_authed_client, session):
    feed = await _feed(session)

    r = await admin_authed_client.delete(f"/admin/feeds/{feed.id}")

    assert r.status_code == 204
    session.expunge_all()
    assert await session.get(Feed, feed.id) is None


async def test_delete_unknown_feed(admin_authed_client):
    r = await admin_authed_client.delete(f"/admin/feeds/{uuid4()}")
    assert (r.status_code, r.json()["detail"]) == (404, "feed_not_found")


async def test_the_retired_sources_api_is_gone(admin_authed_client):
    """NEU-2686: feeds are the only trust decision, so `/admin/sources` no longer exists."""
    resp = await admin_authed_client.get("/admin/sources")
    assert resp.status_code == 404
