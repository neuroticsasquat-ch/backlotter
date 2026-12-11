"""The retrieval link path in the `link` pipeline (NEU-999) — since NEU-1004 the *only*
link path. It decides from each story's own candidate set, rejects the zero-candidate
majority without a model call, and keeps those rejects out of `StageCounts.processed` so the
one guard on the one lossy stage survives an outage."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from tests.fixtures.gateway import StubGateway
from upmovies.catalog.models import Film
from upmovies.ingest.models import (
    IngestRun,
    LinkRetrievalProbe,
    RunRetrievalHealth,
    RunRuleVerdictHealth,
)
from upmovies.ingest.runs import create_run
from upmovies.link.pipeline import run_link_ingest
from upmovies.link.rule import RuleVerdict, decide
from upmovies.llm import CallResult, Prompt
from upmovies.news.models import Story


class _FakeClient:
    """Links every story to its own candidate 1 and clusters whatever it is given, recording
    each link request so a test can assert what the model was — and was not — shown."""

    def __init__(self):
        self.link_requests: list[Prompt] = []

    async def complete_call(self, *, model, prompt, calls):
        if "entity-linking classifier" in prompt.stable_prefix:
            self.link_requests.append(prompt)
            stories = json.loads(prompt.user)["stories"]
            return calls.record(
                CallResult(
                    text=json.dumps(
                        [
                            {"id": s["id"], "film": 1, "confidence": 0.95, "reason": "about"}
                            for s in stories
                        ]
                    )
                )
            )
        new_ns = [s["n"] for s in json.loads(prompt.user)["new_stories"]]
        return calls.record(
            CallResult(
                text=json.dumps(
                    {
                        "events": [
                            {
                                "existing": None,
                                "type": "trailer",
                                "confidence": "confirmed",
                                "stories": new_ns,
                            }
                        ]
                    }
                )
            )
        )


class _OutageClient(_FakeClient):
    """Every model call raises — a total Anthropic outage. Retrieval still runs: it is pure
    and needs no network, which is exactly what makes this failure mode reachable."""

    async def complete_call(self, *, model, prompt, calls):
        raise RuntimeError("boom")


async def _catalog(session, *, films: dict[int, str], stories: dict[str, str]) -> dict[str, Film]:
    """`films` as {tmdb_id: title} and `stories` as {url: headline}, all pending."""
    by_title = {title: Film(tmdb_id=tmdb_id, title=title) for tmdb_id, title in films.items()}
    session.add_all(by_title.values())
    await session.flush()
    for url, title in stories.items():
        session.add(
            Story(
                source="X",
                url=url,
                title=title,
                published_at=datetime.now(UTC) - timedelta(days=1),
                link_status="pending",
                raw={"summary": ""},
            )
        )
    await session.commit()
    return by_title


async def _run(session, *, client=None, batch_size=10, **kwargs):
    # The mean-candidate floor (NEU-2780) is disarmed unless a test sets it: these corpora are a
    # film or two, so every mean is far under the production floor of 20, and a test of the
    # ceiling or the soft tier must not pass or fail on the floor instead.
    kwargs.setdefault("retrieval_min_mean_candidates", 0.0)
    # The audit sample (NEU-2957) is random at its production rate, so it is off unless a test
    # sets it: a test of `on` must not send a rule rejection to the model by chance.
    kwargs.setdefault("rule_audit_rate", 0.0)
    run_id = await create_run(session, kind="link")
    await session.commit()
    await run_link_ingest(
        session_factory=lambda: session,
        gateway=StubGateway(client or _FakeClient()),
        run_id=run_id,
        model="claude-haiku-4-5",
        cluster_model="claude-sonnet-4-6",
        recency_days=45,
        batch_size=batch_size,
        floor=0.7,
        **kwargs,
    )
    return run_id


async def _stories(session) -> dict[str, Story]:
    return {
        s.url: s
        for s in (
            await session.execute(select(Story), execution_options={"populate_existing": True})
        )
        .scalars()
        .all()
    }


async def _run_row(session, run_id) -> IngestRun:
    return (
        await session.execute(
            select(IngestRun).where(IngestRun.id == run_id),
            execution_options={"populate_existing": True},
        )
    ).scalar_one()


async def _health(session, run_id) -> RunRetrievalHealth | None:
    return (
        await session.execute(
            select(RunRetrievalHealth).where(RunRetrievalHealth.run_id == run_id),
            execution_options={"populate_existing": True},
        )
    ).scalar_one_or_none()


async def _rule_health(session, run_id) -> RunRuleVerdictHealth | None:
    return (
        await session.execute(
            select(RunRuleVerdictHealth).where(RunRuleVerdictHealth.run_id == run_id),
            execution_options={"populate_existing": True},
        )
    ).scalar_one_or_none()


class TestRetrievalDecides:
    async def test_a_retrieved_film_is_linked_from_the_storys_own_candidates(self, session):
        films = await _catalog(
            session, films={1: "Runner"}, stories={"https://e/hit": "Runner wraps filming"}
        )

        await _run(session)

        story = (await _stories(session))["https://e/hit"]
        assert (story.link_status, story.film_id) == ("linked", films["Runner"].id)

    async def test_the_prompt_carries_candidates_instead_of_a_roster(self, session):
        # The point of the whole project: the catalog leaves the stable prefix, so the
        # prefix stops scaling with catalog size (spec §4.2).
        await _catalog(
            session, films={1: "Runner"}, stories={"https://e/hit": "Runner wraps filming"}
        )
        client = _FakeClient()

        await _run(session, client=client)

        prompt = client.link_requests[0]
        assert "ROSTER" not in prompt.stable_prefix
        story = json.loads(prompt.user)["stories"][0]
        assert [c["title"] for c in story["candidates"]] == ["Runner"]

    async def test_only_the_storys_own_candidates_are_offered(self, session):
        await _catalog(
            session,
            films={1: "Runner", 2: "Sunup"},
            stories={"https://e/hit": "Runner wraps filming"},
        )
        client = _FakeClient()

        await _run(session, client=client)

        story = json.loads(client.link_requests[0].user)["stories"][0]
        assert [c["title"] for c in story["candidates"]] == ["Runner"]


class _MentionClient(_FakeClient):
    """Links a story whose headline says "wraps" and rejects any other as a mention, so one
    batch carries both model verdicts."""

    async def complete_call(self, *, model, prompt, calls):
        if "entity-linking classifier" not in prompt.stable_prefix:
            return await super().complete_call(model=model, prompt=prompt, calls=calls)
        self.link_requests.append(prompt)
        stories = json.loads(prompt.user)["stories"]
        return calls.record(
            CallResult(
                text=json.dumps(
                    [
                        {
                            "id": s["id"],
                            "film": 1,
                            "confidence": 0.95,
                            "reason": "about" if "wraps" in s["title"] else "mention",
                        }
                        for s in stories
                    ]
                )
            )
        )


class TestWhoDecided:
    """`link_decided_by` and `link_rule` (NEU-2951, rule-verdicts spec §4.8)."""

    async def test_a_model_verdict_is_stamped_model_whether_linked_or_rejected(self, session):
        await _catalog(
            session,
            films={1: "Runner"},
            stories={
                "https://e/hit": "Runner wraps filming",
                "https://e/mention": "Runner star seen at a premiere",
            },
        )

        await _run(session, client=_MentionClient())

        rows = await _stories(session)
        hit, mention = rows["https://e/hit"], rows["https://e/mention"]
        assert (hit.link_status, hit.link_decided_by) == ("linked", "model")
        assert (mention.link_status, mention.link_note) == ("rejected", "mention")
        assert mention.link_decided_by == "model"
        # Nothing runs the rule beside the model yet, so no model verdict carries one.
        assert hit.link_rule is None and mention.link_rule is None

    async def test_a_zero_candidate_rejection_is_stamped_with_the_no_candidates_rule(self, session):
        await _catalog(
            session,
            films={1: "Runner"},
            stories={"https://e/miss": "Unrelated television coverage"},
        )

        await _run(session)

        story = (await _stories(session))["https://e/miss"]
        assert story.link_decided_by == "rule"
        assert story.link_rule == {"outcome": "reject", "rule": "no-candidates"}
        assert story.link_note == "no-candidates"

    async def test_a_story_the_stage_never_decided_has_neither_column(self, session):
        await _catalog(
            session,
            films={1: "Runner"},
            stories={"https://e/hit": "Runner wraps filming"},
        )
        session.add(
            Story(
                source="X",
                url="https://e/old",
                title="Runner wraps filming",
                # Outside the recency window, so the run leaves it pending.
                published_at=datetime.now(UTC) - timedelta(days=400),
                link_status="pending",
                raw={"summary": ""},
            )
        )
        await session.commit()

        await _run(session)

        rows = await _stories(session)
        assert rows["https://e/hit"].link_decided_by == "model"
        old = rows["https://e/old"]
        assert old.link_status == "pending"
        assert (old.link_decided_by, old.link_rule) == (None, None)


_SHADOW_STORIES = {
    "https://e/hit": "Runner wraps filming",
    "https://e/mention": "Runner star seen at a premiere",
    "https://e/miss": "Unrelated television coverage",
}


class TestRuleShadow:
    """The rule's reject side in shadow (NEU-2952, rule-verdicts spec §4.9): its verdict is
    stored beside the model's, and the model still decides every story."""

    @pytest.mark.parametrize("mode", ["off", "shadow"])
    async def test_shadow_stores_the_rules_verdict_and_changes_no_outcome(
        self, session, monkeypatch, mode
    ):
        calls = []

        def counted(headline, dek, candidates):
            calls.append(headline)
            return decide(headline, dek, candidates)

        monkeypatch.setattr("upmovies.link.pipeline.decide", counted)
        films = await _catalog(session, films={1: "Runner"}, stories=_SHADOW_STORIES)

        run_id = await _run(session, client=_MentionClient(), rule_reject_mode=mode)

        rows = await _stories(session)
        # The same input gives the same verdicts in every mode: shadow changes no outcome.
        assert {
            url: (s.link_status, s.film_id, s.link_note, s.link_decided_by)
            for url, s in rows.items()
        } == {
            "https://e/hit": ("linked", films["Runner"].id, None, "model"),
            "https://e/mention": ("rejected", None, "mention", "model"),
            "https://e/miss": ("rejected", None, "no-candidates", "rule"),
        }
        assert (await _run_row(session, run_id)).status == "succeeded"
        # The zero-candidate rejection keeps its own record and never reaches `decide`.
        assert rows["https://e/miss"].link_rule == {"outcome": "reject", "rule": "no-candidates"}

        if mode == "off":
            assert calls == []
            assert rows["https://e/hit"].link_rule is None
            assert rows["https://e/mention"].link_rule is None
            assert await _rule_health(session, run_id) is None
            return
        # "Runner" is only a common word in both headlines, so the rule rejects both, including
        # the one the model linked.
        assert sorted(calls) == sorted(
            rows[u].title for u in ("https://e/hit", "https://e/mention")
        )
        for url in ("https://e/hit", "https://e/mention"):
            assert rows[url].link_rule == {
                "outcome": "reject",
                "film_id": None,
                "rule": "no-credible-mention",
                "evidence": {
                    "candidates": 1,
                    "discounted": [{"film_id": str(films["Runner"].id), "title": "Runner"}],
                },
            }, url
        # One health row: the rule saw the two stories with candidates and rejected both; the
        # model rejected one (agree) and linked the other (disagree). The zero-candidate
        # rejection is retrieval health's, not this row's.
        health = await _rule_health(session, run_id)
        assert health is not None
        assert (
            health.stories_seen,
            health.rule_links,
            health.rule_rejections,
            health.undecided,
            health.reject_agree,
            health.reject_disagree,
            health.link_agree,
            health.link_disagree,
            health.audited,
            health.audit_agree,
        ) == (2, 0, 2, 0, 1, 1, 0, 0, 0, 0)

    async def test_a_failed_health_write_still_finalizes_the_run_succeeded(
        self, session, monkeypatch
    ):
        def broken(**kwargs):
            raise RuntimeError("write broke")

        monkeypatch.setattr("upmovies.link.pipeline.RunRuleVerdictHealth", broken)
        await _catalog(session, films={1: "Runner"}, stories=_SHADOW_STORIES)

        run_id = await _run(session, client=_MentionClient(), rule_reject_mode="shadow")

        assert (await _run_row(session, run_id)).status == "succeeded"
        assert await _rule_health(session, run_id) is None

    async def test_a_failing_rule_leaves_the_model_verdict_standing(self, session, monkeypatch):
        def flaky(headline, dek, candidates):
            if "wraps" in headline:
                raise RuntimeError("rule broke")
            return decide(headline, dek, candidates)

        monkeypatch.setattr("upmovies.link.pipeline.decide", flaky)
        films = await _catalog(session, films={1: "Runner"}, stories=_SHADOW_STORIES)

        run_id = await _run(session, client=_MentionClient(), rule_reject_mode="shadow")

        rows = await _stories(session)
        hit, mention = rows["https://e/hit"], rows["https://e/mention"]
        assert (hit.link_status, hit.film_id, hit.link_decided_by) == (
            "linked",
            films["Runner"].id,
            "model",
        )
        assert hit.link_rule is None
        # The failure is the one story's: the rest of the batch still carries its verdict.
        assert mention.link_rule is not None
        assert (mention.link_status, mention.link_decided_by) == ("rejected", "model")
        assert (await _run_row(session, run_id)).status == "succeeded"

    async def test_an_outage_rolls_the_shadow_verdicts_back_with_the_batch(self, session):
        await _catalog(session, films={1: "Runner"}, stories=_SHADOW_STORIES)

        run_id = await _run(session, client=_OutageClient(), rule_reject_mode="shadow")

        rows = await _stories(session)
        # The stories the model never decided stay pending with no rule record, so the next
        # run decides them whole; the zero-candidate rejection committed before the call.
        for url in ("https://e/hit", "https://e/mention"):
            assert (rows[url].link_status, rows[url].link_rule) == ("pending", None), url
        assert rows["https://e/miss"].link_decided_by == "rule"
        # Nor do the rolled-back verdicts reach the run's health row.
        health = await _rule_health(session, run_id)
        assert health is not None and health.stories_seen == 0


def _undecided_when_wrapping(monkeypatch):
    """Patch the rule so the "wraps" headline is undecided and every other story gets the real
    rule's verdict, which on `_SHADOW_STORIES` is a `no-credible-mention` rejection."""

    def rule(headline, dek, candidates):
        if "wraps" in headline:
            return RuleVerdict(outcome="undecided", film_id=None, rule="none")
        return decide(headline, dek, candidates)

    monkeypatch.setattr("upmovies.link.pipeline.decide", rule)


def _sent_titles(client) -> list[str]:
    return [s["title"] for p in client.link_requests for s in json.loads(p.user)["stories"]]


class TestRuleRejectOn:
    """The reject side cut over (NEU-2956, rule-verdicts spec §4.8–4.9): a rule rejection
    skips the model; undecided stories and rule links still go to it (ADR-0033)."""

    async def test_a_rule_rejection_skips_the_model_and_is_stored_as_the_rules(
        self, session, monkeypatch
    ):
        _undecided_when_wrapping(monkeypatch)
        films = await _catalog(session, films={1: "Runner"}, stories=_SHADOW_STORIES)
        client = _MentionClient()

        run_id = await _run(session, client=client, rule_reject_mode="on")

        # Only the undecided story reaches the model.
        assert _sent_titles(client) == ["Runner wraps filming"]
        rows = await _stories(session)
        mention = rows["https://e/mention"]
        assert (
            mention.link_status,
            mention.film_id,
            mention.link_confidence,
            mention.link_note,
            mention.link_decided_by,
        ) == ("rejected", None, None, "rule-reject:no-credible-mention", "rule")
        assert mention.linked_at is not None
        assert mention.link_rule == {
            "outcome": "reject",
            "film_id": None,
            "rule": "no-credible-mention",
            "evidence": {
                "candidates": 1,
                "discounted": [{"film_id": str(films["Runner"].id), "title": "Runner"}],
            },
        }
        hit = rows["https://e/hit"]
        assert (hit.link_status, hit.film_id, hit.link_decided_by) == (
            "linked",
            films["Runner"].id,
            "model",
        )
        assert hit.link_rule == {
            "outcome": "undecided",
            "film_id": None,
            "rule": "none",
            "evidence": {},
        }
        run = await _run_row(session, run_id)
        assert run.status == "succeeded"
        assert run.detail is not None and run.detail.startswith("linked 1, rejected 2")
        # The rule rejection counts on the rule's side and in no agreement: no model judged it.
        health = await _rule_health(session, run_id)
        assert health is not None
        assert (
            health.stories_seen,
            health.rule_rejections,
            health.undecided,
            health.reject_agree,
            health.reject_disagree,
        ) == (2, 1, 1, 0, 0)

    async def test_a_rule_link_still_goes_to_the_model(self, session, monkeypatch):
        def rule(headline, dek, candidates):
            return RuleVerdict(
                outcome="link",
                film_id=candidates.film_id_for_index(1),
                rule="quoted-title+person",
            )

        monkeypatch.setattr("upmovies.link.pipeline.decide", rule)
        films = await _catalog(
            session, films={1: "Runner"}, stories={"https://e/hit": "Runner wraps filming"}
        )
        client = _MentionClient()

        await _run(session, client=client, rule_reject_mode="on")

        assert _sent_titles(client) == ["Runner wraps filming"]
        hit = (await _stories(session))["https://e/hit"]
        # The model's link, with the model's confidence; the rule's is information only.
        assert (hit.link_status, hit.link_confidence, hit.link_decided_by) == (
            "linked",
            0.95,
            "model",
        )
        assert hit.link_rule is not None
        assert hit.link_rule["outcome"] == "link"
        assert hit.link_rule["film_id"] == str(films["Runner"].id)

    async def test_every_story_rule_rejected_makes_no_model_call(self, session):
        await _catalog(session, films={1: "Runner"}, stories=_SHADOW_STORIES)
        client = _MentionClient()

        run_id = await _run(session, client=client, rule_reject_mode="on")

        assert client.link_requests == []
        rows = await _stories(session)
        assert {u: (s.link_note, s.link_decided_by) for u, s in rows.items()} == {
            "https://e/hit": ("rule-reject:no-credible-mention", "rule"),
            "https://e/mention": ("rule-reject:no-credible-mention", "rule"),
            "https://e/miss": ("no-candidates", "rule"),
        }
        assert (await _run_row(session, run_id)).status == "succeeded"

    async def test_an_outage_still_fails_the_run_although_the_rule_disposed_of_stories(
        self, session, monkeypatch
    ):
        _undecided_when_wrapping(monkeypatch)
        await _catalog(session, films={1: "Runner"}, stories=_SHADOW_STORIES)

        run_id = await _run(session, client=_OutageClient(), rule_reject_mode="on")

        run = await _run_row(session, run_id)
        # Rule rejections are not `processed` (spec §4.9, ADR-0009): the outage still reads
        # as 0 processed, 1 failed, and the fail-fast daily chain stops.
        assert run.status == "failed"
        assert run.error is not None and "link stage produced nothing" in run.error
        rows = await _stories(session)
        # Committed before the call, so the outage does not take the rule rejection back...
        assert rows["https://e/mention"].link_decided_by == "rule"
        assert rows["https://e/mention"].link_status == "rejected"
        # ...while the story the model never decided stays pending with no rule record, to be
        # decided whole next run.
        hit = rows["https://e/hit"]
        assert (hit.link_status, hit.link_rule) == ("pending", None)
        health = await _rule_health(session, run_id)
        assert health is not None
        assert (health.stories_seen, health.rule_rejections, health.undecided) == (1, 1, 0)


def _audit(story: Story) -> dict | None:
    return (story.link_rule or {}).get("audit")


async def _seed_audit_history(session, rows: list[tuple[int, int, int]]) -> None:
    """Earlier link runs' health rows, as `(days ago, audited, audit_agree)`."""
    now = datetime.now(UTC)
    for days_ago, audited, agree in rows:
        run_id = await create_run(session, kind="link")
        session.add(
            RunRuleVerdictHealth(
                run_id=run_id,
                stories_seen=audited,
                rule_rejections=audited,
                audited=audited,
                audit_agree=agree,
                created_at=now - timedelta(days=days_ago, hours=1),
            )
        )
    await session.commit()


# Seven daily runs of ten audits, eight agreeing: 56/70 = 80%, under the 90% hard floor.
_BREACHING_WEEK = [(day, 10, 8) for day in range(7)]


class TestRuleAudit:
    """The audit sample (NEU-2957, rule-verdicts spec §4.9): with the reject side `on`, a share
    of rule rejections still reaches the model. The rule verdict stands, the model's answer is
    stored under `link_rule.audit`, and agreement over 7 days can fail the run."""

    async def test_at_rate_one_every_rule_rejection_is_audited_and_keeps_its_verdict(self, session):
        films = await _catalog(session, films={1: "Runner"}, stories=_SHADOW_STORIES)
        client = _MentionClient()

        run_id = await _run(session, client=client, rule_reject_mode="on", rule_audit_rate=1.0)

        # Both rule rejections reach the model; the zero-candidate rejection does not.
        assert sorted(_sent_titles(client)) == sorted(
            [_SHADOW_STORIES["https://e/hit"], _SHADOW_STORIES["https://e/mention"]]
        )
        rows = await _stories(session)
        for url in ("https://e/hit", "https://e/mention"):
            story = rows[url]
            assert (
                story.link_status,
                story.film_id,
                story.link_confidence,
                story.link_note,
                story.link_decided_by,
            ) == ("rejected", None, None, "rule-reject:no-credible-mention", "rule"), url
        # The model linked the "wraps" story and called the other a mention.
        assert _audit(rows["https://e/hit"]) == {
            "outcome": "link",
            "film_id": str(films["Runner"].id),
            "note": None,
        }
        assert _audit(rows["https://e/mention"]) == {
            "outcome": "reject",
            "film_id": None,
            "note": "mention",
        }
        run = await _run_row(session, run_id)
        assert run.status == "succeeded"
        # An audit is not a model verdict on the story: nothing was linked.
        assert run.detail is not None and run.detail.startswith("linked 0, rejected 3")
        health = await _rule_health(session, run_id)
        assert health is not None
        assert (
            health.rule_rejections,
            health.reject_agree,
            health.reject_disagree,
            health.audited,
            health.audit_agree,
        ) == (2, 0, 0, 2, 1)

    async def test_at_rate_zero_no_rule_rejection_reaches_the_model(self, session):
        await _catalog(session, films={1: "Runner"}, stories=_SHADOW_STORIES)
        client = _MentionClient()

        run_id = await _run(session, client=client, rule_reject_mode="on", rule_audit_rate=0.0)

        assert client.link_requests == []
        rows = await _stories(session)
        assert all("audit" not in (s.link_rule or {}) for s in rows.values())
        health = await _rule_health(session, run_id)
        assert health is not None and (health.audited, health.audit_agree) == (0, 0)

    async def test_an_audit_sits_beside_the_undecided_stories_in_one_call(
        self, session, monkeypatch
    ):
        _undecided_when_wrapping(monkeypatch)
        films = await _catalog(session, films={1: "Runner"}, stories=_SHADOW_STORIES)
        client = _MentionClient()

        await _run(session, client=client, rule_reject_mode="on", rule_audit_rate=1.0)

        assert len(client.link_requests) == 1
        rows = await _stories(session)
        # The undecided story is the model's verdict as ever; the audited one stays the rule's.
        hit = rows["https://e/hit"]
        assert (hit.link_status, hit.film_id, hit.link_decided_by) == (
            "linked",
            films["Runner"].id,
            "model",
        )
        assert _audit(hit) is None
        mention = rows["https://e/mention"]
        assert (mention.link_status, mention.link_decided_by) == ("rejected", "rule")
        assert (_audit(mention) or {})["outcome"] == "reject"

    async def test_an_outage_loses_only_the_audit(self, session):
        await _catalog(session, films={1: "Runner"}, stories=_SHADOW_STORIES)

        run_id = await _run(
            session, client=_OutageClient(), rule_reject_mode="on", rule_audit_rate=1.0
        )

        rows = await _stories(session)
        for url in ("https://e/hit", "https://e/mention"):
            story = rows[url]
            assert (story.link_status, story.link_decided_by) == ("rejected", "rule"), url
            assert _audit(story) is None, url
        health = await _rule_health(session, run_id)
        assert health is not None and (health.rule_rejections, health.audited) == (2, 0)

    async def test_a_week_under_the_hard_floor_fails_the_run(self, session):
        # A row from before the window agrees perfectly and would lift the week above the floor
        # if it were read.
        await _seed_audit_history(session, [*_BREACHING_WEEK, (8, 1000, 1000)])
        await _catalog(session, films={1: "Runner"}, stories=_SHADOW_STORIES)

        run_id = await _run(session, client=_MentionClient(), rule_reject_mode="on")

        run = await _run_row(session, run_id)
        assert run.status == "failed"
        assert run.error is not None
        assert "rule audit agreement 56/70" in run.error and "hard floor" in run.error
        # The verdicts the run reached still stand.
        rows = await _stories(session)
        assert rows["https://e/mention"].link_note == "rule-reject:no-credible-mention"

    async def test_this_runs_own_audits_count_toward_the_window(self, session):
        # 43/48 in the history alone, under the minimum. This run's two audits split one-one,
        # which makes 44/50 = 88%: the minimum is met, and the hard floor breached, only with
        # this run's own audits counted.
        await _seed_audit_history(session, [(1, 48, 43)])
        await _catalog(session, films={1: "Runner"}, stories=_SHADOW_STORIES)

        run_id = await _run(
            session, client=_MentionClient(), rule_reject_mode="on", rule_audit_rate=1.0
        )

        run = await _run_row(session, run_id)
        assert run.status == "failed"
        assert run.error is not None and "44/50" in run.error

    async def test_under_the_minimum_count_nothing_fires(self, session):
        await _seed_audit_history(session, [(1, 49, 0)])
        await _catalog(session, films={1: "Runner"}, stories=_SHADOW_STORIES)

        run_id = await _run(session, client=_MentionClient(), rule_reject_mode="on")

        assert (await _run_row(session, run_id)).status == "succeeded"

    async def test_a_soft_breach_logs_and_the_run_succeeds(self, session, caplog):
        # 95/100: under the 97% soft floor, over the 90% hard one.
        await _seed_audit_history(session, [(1, 100, 95)])
        await _catalog(session, films={1: "Runner"}, stories=_SHADOW_STORIES)

        with caplog.at_level("WARNING", logger="upmovies.link.pipeline"):
            run_id = await _run(session, client=_MentionClient(), rule_reject_mode="on")

        assert (await _run_row(session, run_id)).status == "succeeded"
        assert any(
            r.levelname == "WARNING" and "soft floor" in r.getMessage() for r in caplog.records
        )

    async def test_in_shadow_the_window_is_not_judged(self, session):
        # Flipping back to shadow is how a hard breach is answered, so shadow must not trip it.
        await _seed_audit_history(session, _BREACHING_WEEK)
        await _catalog(session, films={1: "Runner"}, stories=_SHADOW_STORIES)

        run_id = await _run(session, client=_MentionClient(), rule_reject_mode="shadow")

        assert (await _run_row(session, run_id)).status == "succeeded"


class TestZeroCandidateRejection:
    async def test_a_story_with_no_candidates_is_rejected_without_a_model_call(self, session):
        await _catalog(
            session,
            films={1: "Runner"},
            stories={"https://e/miss": "Unrelated television coverage"},
        )
        client = _FakeClient()

        await _run(session, client=client)

        story = (await _stories(session))["https://e/miss"]
        assert (story.link_status, story.link_note) == ("rejected", "no-candidates")
        assert story.film_id is None
        assert story.linked_at is not None
        # Where the cost saving lands: the majority of the stage's workload never calls out.
        assert client.link_requests == []

    async def test_a_mixed_batch_calls_only_for_the_stories_with_candidates(self, session):
        await _catalog(
            session,
            films={1: "Runner"},
            stories={
                "https://e/hit": "Runner wraps filming",
                "https://e/miss": "Unrelated television coverage",
            },
        )
        client = _FakeClient()

        await _run(session, client=client)

        sent = json.loads(client.link_requests[0].user)["stories"]
        assert len(sent) == 1
        rows = await _stories(session)
        assert rows["https://e/hit"].link_status == "linked"
        assert rows["https://e/miss"].link_note == "no-candidates"


class TestZeroCandidateRejectsAreNotProcessed:
    async def test_an_outage_still_fails_the_run_when_most_stories_had_no_candidates(self, session):
        """The regression this ticket exists to prevent. `StageCounts.total_failure` returns
        `False` the instant `processed > 0`, so counting zero-candidate rejects as processed
        would let a total Anthropic outage finalize `succeeded` — and `link` being lossy, the
        failed stories would age out and be gone (ADR-0009)."""
        await _catalog(
            session,
            films={1: "Runner"},
            stories={
                "https://e/hit": "Runner wraps filming",
                "https://e/miss-a": "Unrelated television coverage",
                "https://e/miss-b": "A games console retrospective",
            },
        )

        run_id = await _run(session, client=_OutageClient())

        rows = await _stories(session)
        # The rejects stand: no model decided them, so no model outage can undo them.
        assert rows["https://e/miss-a"].link_note == "no-candidates"
        assert rows["https://e/miss-b"].link_note == "no-candidates"
        # The story that needed the classifier stays pending for a later run to retry.
        assert rows["https://e/hit"].link_status == "pending"

        run = await _run_row(session, run_id)
        assert run.status == "failed"
        assert run.error and "link stage" in run.error

    async def test_a_run_whose_stories_all_had_candidates_still_fails_on_an_outage(self, session):
        await _catalog(
            session, films={1: "Runner"}, stories={"https://e/hit": "Runner wraps filming"}
        )

        run_id = await _run(session, client=_OutageClient())

        assert (await _run_row(session, run_id)).status == "failed"

    async def test_a_run_of_nothing_but_zero_candidate_stories_is_not_an_outage(self, session):
        """0 processed / 0 failed is an idempotent no-op, which `StageCounts` reads correctly.
        An index build that broke and zeroed every story is the *retrieval-health* hard
        breach's job — two different failures, two different guards (see `TestHardBreach`)."""
        await _catalog(
            session,
            films={1: "Runner"},
            stories={"https://e/miss": "Unrelated television coverage"},
        )

        run_id = await _run(session)

        assert (await _run_row(session, run_id)).status == "succeeded"


class TestRetrievalHealth:
    async def test_the_health_row_counts_every_story_retrieval_ran_over(self, session):
        await _catalog(
            session,
            films={1: "Runner"},
            stories={
                "https://e/hit": "Runner wraps filming",
                "https://e/miss": "Unrelated television coverage",
            },
        )

        run_id = await _run(session)

        health = await _health(session, run_id)
        assert health is not None
        assert (health.stories_retrieved, health.zero_candidate_stories) == (2, 1)
        assert health.mean_candidates == pytest.approx(0.5)

    async def test_it_writes_no_probe_rows(self, session):
        # A probe adjudicates retrieval against a *roster* pick. With the roster gone there
        # is no second opinion to compare against, so the table stays shadow-only.
        await _catalog(
            session, films={1: "Runner"}, stories={"https://e/hit": "Runner wraps filming"}
        )

        run_id = await _run(session)

        probes = (
            (
                await session.execute(
                    select(LinkRetrievalProbe).where(LinkRetrievalProbe.run_id == run_id),
                    execution_options={"populate_existing": True},
                )
            )
            .scalars()
            .all()
        )
        assert list(probes) == []

    async def test_health_is_recorded_even_when_the_run_had_nothing_pending(self, session):
        await _catalog(session, films={1: "Runner"}, stories={})

        run_id = await _run(session)

        health = await _health(session, run_id)
        assert health is not None
        assert (health.stories_retrieved, health.mean_candidates) == (0, None)


class TestHardBreach:
    """The hard tier of the two-tier guard (ADR-0010, NEU-1002): a zero-candidate rate past
    threshold, or a mean offered set under the floor (NEU-2780), finalizes the run `failed`,
    which is what makes `run_daily` abort and ping the deadman down — the pipeline's only
    alerting channel."""

    async def test_a_breaching_rate_fails_the_run(self, session):
        await _catalog(
            session,
            films={1: "Runner"},
            stories={
                "https://e/hit": "Runner wraps filming",
                "https://e/miss-a": "Unrelated television coverage",
                "https://e/miss-b": "A games console retrospective",
            },
        )

        run_id = await _run(
            session, retrieval_max_zero_candidate_rate=0.5, retrieval_health_min_stories=3
        )

        run = await _run_row(session, run_id)
        assert run.status == "failed"
        assert run.error and "no candidates" in run.error
        # The ceiling alone tripped: `_run` leaves the mean floor disarmed.
        assert "mean offered set" not in run.error

    async def test_the_stories_it_did_link_still_stand(self, session):
        """A breach is an alert, not a rollback. `link` is lossy, so a run undone after the
        fact would re-run over an empty backlog — the links that committed are the best
        outcome available, and the `failed` status is what stops the chain publishing on top
        of them."""
        films = await _catalog(
            session,
            films={1: "Runner"},
            stories={
                "https://e/hit": "Runner wraps filming",
                "https://e/miss-a": "Unrelated television coverage",
                "https://e/miss-b": "A games console retrospective",
            },
        )

        await _run(session, retrieval_max_zero_candidate_rate=0.5, retrieval_health_min_stories=3)

        rows = await _stories(session)
        assert (rows["https://e/hit"].link_status, rows["https://e/hit"].film_id) == (
            "linked",
            films["Runner"].id,
        )
        assert rows["https://e/miss-a"].link_note == "no-candidates"

    async def test_a_thin_backlog_does_not_fail_the_chain(self, session):
        """The minimum-denominator rule. Every one of these stories is a zero-candidate
        reject — a 100% rate — and the run still succeeds, because three stories cannot tell
        a retrieval collapse from a quiet news day."""
        await _catalog(
            session,
            films={1: "Runner"},
            stories={
                "https://e/miss-a": "Unrelated television coverage",
                "https://e/miss-b": "A games console retrospective",
            },
        )

        run_id = await _run(
            session, retrieval_max_zero_candidate_rate=0.25, retrieval_health_min_stories=50
        )

        assert (await _run_row(session, run_id)).status == "succeeded"

    async def test_a_healthy_run_is_untouched(self, session):
        await _catalog(
            session, films={1: "Runner"}, stories={"https://e/hit": "Runner wraps filming"}
        )

        # One story with one candidate is a mean of 1.0: exactly the floor, which passes.
        run_id = await _run(
            session,
            retrieval_max_zero_candidate_rate=0.25,
            retrieval_min_mean_candidates=1.0,
            retrieval_health_min_stories=1,
        )

        assert (await _run_row(session, run_id)).status == "succeeded"

    async def test_a_collapsed_mean_fails_the_run(self, session):
        """The mean floor (NEU-2780): every story found a candidate, so the zero-candidate
        ceiling is quiet, but each was offered too few — the shape a mis-set T leaves. The
        run fails and its error names the mean, not the ceiling."""
        await _catalog(
            session,
            films={1: "Runner"},
            stories={
                "https://e/hit-a": "Runner wraps filming",
                "https://e/hit-b": "Runner adds a cast member",
                "https://e/hit-c": "Runner sets a premiere",
            },
        )

        run_id = await _run(
            session, retrieval_min_mean_candidates=2.0, retrieval_health_min_stories=3
        )

        run = await _run_row(session, run_id)
        assert run.status == "failed"
        assert run.error and "mean offered set was 1.0" in run.error
        assert "no candidates" not in run.error

    async def test_an_outage_and_a_breach_are_both_reported(self, session):
        """Two guards, kept separate (spec §8): `total_failure` still watches model
        availability on its own narrow "produced nothing at all" rule, and retrieval health
        watches the rate. A run can trip both, and the error says so."""
        await _catalog(
            session,
            films={1: "Runner"},
            stories={
                "https://e/hit": "Runner wraps filming",
                "https://e/miss-a": "Unrelated television coverage",
                "https://e/miss-b": "A games console retrospective",
            },
        )

        run_id = await _run(
            session,
            client=_OutageClient(),
            retrieval_max_zero_candidate_rate=0.5,
            retrieval_health_min_stories=3,
        )

        run = await _run_row(session, run_id)
        assert run.status == "failed"
        assert run.error and "link stage produced nothing" in run.error
        assert "no candidates" in run.error


class TestSoftBreach:
    """The soft tier (ADR-0010, NEU-1088 §3.6): a cap-saturation rate past the warn threshold
    flags the health row and names itself in the run's detail line — and the run still
    succeeds. Saturation had no threshold at all before this, which is why it went 0% to 7.9%
    in three days with nothing raising a hand; it was found by querying prod by hand."""

    async def _saturating(self, session, **kwargs):
        # Two films clear T=0.5 on the same headline ("Runner" is one of two distinct title
        # tokens each), so a cap of 1 discards one that scored — which is saturation.
        await _catalog(
            session,
            films={1: "Runner Alpha", 2: "Runner Beta"},
            stories={"https://e/hit": "Runner news"},
        )
        return await _run(
            session, retrieval_max_candidates=1, retrieval_health_min_stories=1, **kwargs
        )

    async def test_a_drifting_run_flags_the_row_and_names_it_in_the_detail(self, session):
        run_id = await self._saturating(session, retrieval_saturation_warn_rate=0.5)

        health = await _health(session, run_id)
        assert health is not None
        assert (health.saturated_stories, health.soft_breach) == (1, True)
        run = await _run_row(session, run_id)
        assert run.detail is not None and "cap saturation" in run.detail
        # The pre-existing clauses survive: the tier appends, it does not replace.
        assert "linked" in run.detail and "stale-stage rejected" in run.detail

    async def test_the_run_still_succeeds(self, session):
        """The decision the tier turns on. `run_daily` is fail-fast, so a hard tier here would
        publish no summaries at all on a day when nothing was actually broken — and rising
        saturation is drift, the signal that says *retune* rather than *outage*."""
        run_id = await self._saturating(session, retrieval_saturation_warn_rate=0.5)

        run = await _run_row(session, run_id)
        assert run.status == "succeeded"
        assert run.error is None

    async def test_a_run_inside_the_threshold_says_nothing(self, session):
        run_id = await self._saturating(session, retrieval_saturation_warn_rate=1.0)

        health = await _health(session, run_id)
        assert health is not None
        # Still saturated — the count is telemetry and is recorded either way. What the
        # threshold governs is whether that reads as *drift*.
        assert (health.saturated_stories, health.soft_breach) == (1, False)
        run = await _run_row(session, run_id)
        assert run.detail is not None and "cap saturation" not in run.detail

    async def test_the_row_and_the_detail_line_cannot_disagree(self, session):
        """Both come from the one `soft_breach_note` call. Recomputing the flag inside the
        health write would ask a different question — the threshold is a setting, so
        "recompute with the defaults" is not the same as "what did this run breach"."""
        run_id = await self._saturating(session, retrieval_saturation_warn_rate=0.5)

        health = await _health(session, run_id)
        run = await _run_row(session, run_id)
        assert health is not None and run.detail is not None
        assert health.soft_breach == ("cap saturation" in run.detail)
