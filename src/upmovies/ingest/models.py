from datetime import datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from upmovies.catalog.person_dates import DECEASED, IMPLAUSIBLE_AGE
from upmovies.db import Base


class IngestRun(Base):
    """Tracks one execution of an ingestion pipeline. `kind` distinguishes the TMDB
    catalog pipeline from the news-feeds pipeline; both share this operational table,
    which is why it lives in its own `ingest` schema rather than `catalog`/`news`."""

    __tablename__ = "ingest_run"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('tmdb', 'feeds', 'link', 'synthesize', 'sweep', 'providers', 'notify', "
            "'digest', 'purge', 'images')",
            name="ck_ingest_run_kind",
        ),
        CheckConstraint(
            "status IN ('running', 'succeeded', 'failed', 'cancelled')",
            name="ck_ingest_run_status",
        ),
        {"schema": "ingest"},
    )

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    items_processed: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    items_failed: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    last_progress_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    llm_usage: Mapped[list["RunLLMUsage"]] = relationship(
        "RunLLMUsage", cascade="all, delete-orphan", back_populates="run"
    )
    llm_calls: Mapped[list["LLMCall"]] = relationship(
        "LLMCall", cascade="all, delete-orphan", back_populates="run"
    )
    retrieval_probes: Mapped[list["LinkRetrievalProbe"]] = relationship(
        "LinkRetrievalProbe", cascade="all, delete-orphan", back_populates="run"
    )
    retrieval_health_row: Mapped["RunRetrievalHealth | None"] = relationship(
        "RunRetrievalHealth", cascade="all, delete-orphan", back_populates="run", uselist=False
    )
    """Named for the row rather than the concept: the run's retrieval *health* as the admin
    surface reads it also carries recall, which is an aggregate over `LinkRetrievalProbe` and
    not on this row. Keeping the names apart stops a read model that mirrors the concept from
    silently extracting this relationship instead (NEU-997)."""
    rule_verdict_health_row: Mapped["RunRuleVerdictHealth | None"] = relationship(
        "RunRuleVerdictHealth", cascade="all, delete-orphan", back_populates="run", uselist=False
    )


class RunLLMUsage(Base):
    """Per-stage LLM token usage + estimated dollar cost for one ingest run. A `link`-kind run
    writes a `link` and a `cluster` row, plus a `resolve` row on a run whose band of ambiguous
    mentions was not empty; a `synthesize`-kind run writes a `summarize` row. One row per
    (run, stage) — `record_llm_usage` UPSERTs on the unique constraint.

    The stage constraint also allows `source_judge`, a retired stage (NEU-2686) kept so past
    rows stand."""

    __tablename__ = "run_llm_usage"
    __table_args__ = (
        CheckConstraint(
            "stage IN ('link', 'cluster', 'summarize', 'source_judge', 'resolve')",
            name="ck_run_llm_usage_stage",
        ),
        UniqueConstraint("run_id", "stage", name="uq_run_llm_usage_run_stage"),
        {"schema": "ingest"},
    )

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    run_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("ingest.ingest_run.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    stage: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str] = mapped_column(Text, nullable=False)
    batched: Mapped[bool] = mapped_column(Boolean, nullable=False)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    cache_read_input_tokens: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    cache_creation_input_tokens: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False)
    run: Mapped["IngestRun"] = relationship("IngestRun", back_populates="llm_usage")


class LLMCall(Base):
    """One row per *logical* LLM API call — retries folded in, not split out. Sits alongside
    `RunLLMUsage` rather than replacing it: that table's per-(run, stage) grain structurally
    cannot answer the questions provider selection turns on, because latency is not summable
    and cache-hit is not averageable. Deliberately has no unique (run, stage) constraint —
    many rows per stage is the point.

    Cached tokens are stored as the counts the providers report, not as a `cache_hit` boolean;
    "hit" is a predicate over them. Same shape as `RunLLMUsage`, which keeps `pricing` honest."""

    __tablename__ = "llm_call"
    __table_args__ = (
        CheckConstraint(
            "stage IN ('link', 'cluster', 'summarize', 'source_judge', 'resolve')",
            name="ck_llm_call_stage",
        ),
        CheckConstraint("attempts >= 1", name="ck_llm_call_attempts"),
        {"schema": "ingest"},
    )

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    run_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("ingest.ingest_run.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    stage: Mapped[str] = mapped_column(Text, nullable=False)
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    model: Mapped[str] = mapped_column(Text, nullable=False)
    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    cache_read_input_tokens: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    cache_creation_input_tokens: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    latency_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    """Total wall-clock for the logical call, retries included."""
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    """Kept separate from `latency_ms` so retry behaviour stays visible rather than hidden
    inside it."""
    ok: Mapped[bool] = mapped_column(Boolean, nullable=False)
    error_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    parse_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    """NULL when the caller performs no JSON parse — distinct from a parse that failed."""
    truncated: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    """Whether the reply stopped at the `max_tokens` ceiling. What makes `parse_ok=False`
    actionable: truncated and unparseable means raise the ceiling or shrink the batch, while
    not-truncated and unparseable means the model cannot hold the output format. NULL when no
    reply arrived to have been cut off (NEU-1014)."""
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    run: Mapped["IngestRun"] = relationship("IngestRun", back_populates="llm_calls")


class LinkRetrievalProbe(Base):
    """One row per story the **roster linked**, recording what candidate retrieval would
    have offered for it while running in shadow.

    **Historical from the cutover on.** NEU-1004 deleted the roster path and the shadow
    observer with it, so nothing writes this table any more. It is kept because the rows are
    the cutover evidence and `/admin/runs` still reads them for the runs that produced them;
    dropping the table is a separate decision from deleting the code that filled it.

    Grain follows the `LLMCall` precedent rather than the per-run aggregate shape of
    `RunLLMUsage`, because the cutover gate commits to hand-adjudicating a sample of
    disagreements — the roster makes false positives, so retrieval declining to surface one
    is a win a bare percentage scores as a loss. Aggregates cannot support that reading.

    Where the roster rejected and retrieval found nothing, both paths agree and there is
    nothing to inspect, so those are not rows. Linked stories are a minority of a batch,
    which keeps this at tens of rows per run.

    `rank` and `score` are deliberately independent. A pick with a score but no rank was
    lost to the cap (raise K); one with neither never cleared the threshold, which K cannot
    reach at all (ADR-0008) — on the measured corpus those are score-zero misses (§3.1), but
    the column cannot say so, since the retriever reports no score below T. Only
    `RunRetrievalHealth` carries the denominator — the stories that produce it are precisely
    the ones this table does not record."""

    __tablename__ = "link_retrieval_probe"
    __table_args__ = (
        # `retrieved` restates "has a rank"; the constraint stops the two ever disagreeing.
        CheckConstraint("retrieved = (rank IS NOT NULL)", name="ck_link_retrieval_probe_retrieved"),
        CheckConstraint("rank IS NULL OR rank >= 1", name="ck_link_retrieval_probe_rank_positive"),
        # Rank is a position in the set the model was shown, so that set bounds it.
        CheckConstraint(
            "rank IS NULL OR rank <= candidate_count", name="ck_link_retrieval_probe_rank_in_set"
        ),
        # A ranked pick was offered, and nothing is offered without clearing the threshold —
        # so the one pairing the retriever cannot produce is a rank with no score.
        CheckConstraint(
            "rank IS NULL OR score IS NOT NULL", name="ck_link_retrieval_probe_ranked_has_score"
        ),
        CheckConstraint(
            "score IS NULL OR (score >= 0 AND score <= 1)", name="ck_link_retrieval_probe_score"
        ),
        CheckConstraint("candidate_count >= 0", name="ck_link_retrieval_probe_candidate_count"),
        # The grain, enforced. Its leading column also serves the per-run reads, so no
        # separate `run_id` index is carried for queries nobody runs.
        UniqueConstraint("run_id", "story_id", name="uq_link_retrieval_probe_run_story"),
        {"schema": "ingest"},
    )

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    run_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("ingest.ingest_run.id", ondelete="CASCADE"),
        nullable=False,
    )
    story_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("news.story.id", ondelete="CASCADE"), nullable=False
    )
    film_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("catalog.film.id", ondelete="CASCADE"), nullable=False
    )
    """The film the roster picked — the thing retrieval is being measured against.

    Cascades on delete like `story_id`: the column is NOT NULL because the pick *is* the
    measurement, so there is no surviving row to keep. A film vanishing mid-shadow-period
    would invalidate the roster's pick as an oracle anyway, not merely orphan the probe."""
    retrieved: Mapped[bool] = mapped_column(Boolean, nullable=False)
    """Whether the roster's pick was among the candidates the model would have been shown."""
    rank: Mapped[int | None] = mapped_column(Integer, nullable=True)
    """1-based position of the pick in the candidate set; NULL when it was not offered."""
    score: Mapped[float | None] = mapped_column(Float, nullable=True)
    """The pick's retrieval score, present even when the cap discarded it; NULL when it
    never cleared the threshold."""
    candidate_count: Mapped[int] = mapped_column(Integer, nullable=False)
    """Size of the candidate set — post-cap, so it is what the model would have seen."""
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    run: Mapped["IngestRun"] = relationship("IngestRun", back_populates="retrieval_probes")


class RunRetrievalHealth(Base):
    """Per-run retrieval aggregates: the recall denominator plus the health signals.

    Not derivable from `LinkRetrievalProbe`. That table holds only roster-linked stories,
    while every figure here is drawn from *all* stories retrieval ran over — the
    zero-candidate majority (ADR-0009) contributes nothing to the probe by design.

    Unlike `LinkRetrievalProbe`, this row outlived the roster: every `link` run still writes
    one, and the hard-breach guard (NEU-1002, ADR-0010) reads the same numbers."""

    __tablename__ = "run_retrieval_health"
    __table_args__ = (
        CheckConstraint("stories_retrieved >= 0", name="ck_run_retrieval_health_denominator"),
        # Both signals count stories drawn from the denominator; a rate above 1 would mean a
        # miscount, and would silently corrupt the M4 breach guard built on these columns.
        CheckConstraint(
            "zero_candidate_stories BETWEEN 0 AND stories_retrieved",
            name="ck_run_retrieval_health_zero_candidate",
        ),
        CheckConstraint(
            "saturated_stories BETWEEN 0 AND stories_retrieved",
            name="ck_run_retrieval_health_saturated",
        ),
        # No denominator, no average — NULL rather than a 0.0 that reads as "every story
        # got zero candidates".
        CheckConstraint(
            "(stories_retrieved = 0) = (mean_candidates IS NULL)",
            name="ck_run_retrieval_health_mean",
        ),
        # The grain, enforced — one row per run. Also serves the per-run read on /admin/runs.
        UniqueConstraint("run_id", name="uq_run_retrieval_health_run"),
        {"schema": "ingest"},
    )

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    run_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("ingest.ingest_run.id", ondelete="CASCADE"),
        nullable=False,
    )
    stories_retrieved: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    """The denominator: every story retrieval ran over, including those it found nothing for."""
    zero_candidate_stories: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    """Stories retrieval offered nothing for — a rejection without a model call (ADR-0009)."""
    saturated_stories: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    """Stories where the cap discarded a film that had cleared the threshold, so the model
    may never have seen the right one however well it scored."""
    mean_candidates: Mapped[float | None] = mapped_column(Float, nullable=True)
    """Mean candidate-set size per story — post-cap, so it is bounded by K and reads as
    prompt size rather than match volume; `saturated_stories` is what says how often the cap
    bit. NULL when there were no stories to average."""
    soft_breach: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    """Whether this run's cap-saturation rate cleared the warn threshold — retrieval health's
    soft tier (ADR-0010, NEU-1088 §3.6). The run still succeeds: saturation is drift, and
    `run_daily` is fail-fast, so a hard tier here would publish no summaries on a day when
    nothing was actually broken.

    **Stored rather than derived** from `saturated_stories / stories_retrieved` at read time.
    The threshold is a setting precisely so it can move as the catalog grows, and a derived
    flag would silently re-judge every historical run against today's value — turning the one
    question the row exists to answer ("did this look wrong *at the time*?") into a moving
    target. False on every row predating the tier, which is accurate: nothing warned."""
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    run: Mapped["IngestRun"] = relationship("IngestRun", back_populates="retrieval_health_row")


class RunRuleVerdictHealth(Base):
    """Per-run rule-verdict aggregates (rule-verdicts spec §4.9, NEU-2953): how many stories
    the rule decided, and, over the stories that also have a model verdict, how often the two
    agreed. Written by every `link` run whose `LINK_RULE_REJECT_MODE` is not `off`; a run with
    the mode `off` writes none. The tally and its definitions are `link/rule_health.py`.

    The link-side counts are information only: ADR-0033 closed the link side, and nothing
    acts on a rule link."""

    __tablename__ = "run_rule_verdict_health"
    __table_args__ = (
        CheckConstraint("stories_seen >= 0", name="ck_run_rule_verdict_health_denominator"),
        # Every story the rule saw is exactly one of a link, a rejection or undecided, so each
        # count is also within the denominator.
        CheckConstraint(
            "rule_links >= 0 AND rule_rejections >= 0 AND undecided >= 0 "
            "AND rule_links + rule_rejections + undecided = stories_seen",
            name="ck_run_rule_verdict_health_outcomes",
        ),
        # Agreement is counted only where the model also answered, so a side's agreements and
        # disagreements together never exceed that side's verdicts.
        CheckConstraint(
            "reject_agree >= 0 AND reject_disagree >= 0 "
            "AND reject_agree + reject_disagree <= rule_rejections",
            name="ck_run_rule_verdict_health_reject_side",
        ),
        CheckConstraint(
            "link_agree >= 0 AND link_disagree >= 0 AND link_agree + link_disagree <= rule_links",
            name="ck_run_rule_verdict_health_link_side",
        ),
        # The audit samples rule rejections (spec §4.9).
        CheckConstraint(
            "audit_agree >= 0 AND audit_agree <= audited AND audited <= rule_rejections",
            name="ck_run_rule_verdict_health_audit",
        ),
        # The grain, enforced — one row per run.
        UniqueConstraint("run_id", name="uq_run_rule_verdict_health_run"),
        {"schema": "ingest"},
    )

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    run_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("ingest.ingest_run.id", ondelete="CASCADE"),
        nullable=False,
    )
    stories_seen: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    """The denominator: every story the rule returned a verdict for. Zero-candidate rejections
    are not in it; retrieval health counts those."""
    rule_links: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    rule_rejections: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    undecided: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    """Stories the rule left to the model."""
    reject_agree: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    """Rule rejections the model also rejected."""
    reject_disagree: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    """Rule rejections the model linked."""
    link_agree: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    """Rule links the model linked to the same film."""
    link_disagree: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    """Rule links the model rejected or linked to a different film."""
    audited: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    """Rule rejections sent to the model as the audit sample that the model answered
    (NEU-2957). Only with the reject side `on`; an audit the model gave no answer for is not
    counted."""
    audit_agree: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    """Audited rule rejections the model also rejected. Summed with `audited` over the trailing
    7 days for the audit breach (`link.rule_health.audit_breach`)."""
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    run: Mapped["IngestRun"] = relationship("IngestRun", back_populates="rule_verdict_health_row")


class RunClassifierHealth(Base):
    """Per-run classifier health (NEU-3047, D-3047.12): how many stories the inference
    service scored, how many the news-value classifier rejected, and the candidates the
    identity link call was offered. Written by every `link` run under
    `LINK_ARRANGEMENT=identity>cluster-news`; a run under `today` writes none. The band and
    its tiers are `link/classifier_health.py`.

    The model checksums are what the service's `/health` reported at the run's start, so a
    row says which models judged its stories."""

    __tablename__ = "run_classifier_health"
    __table_args__ = (
        CheckConstraint(
            "stories_scored >= 0 AND classifier_rejections >= 0 "
            "AND classifier_rejections <= stories_scored",
            name="ck_run_classifier_health_counts",
        ),
        CheckConstraint(
            "candidates_retrieved >= 0 AND candidates_offered >= 0 "
            "AND candidates_offered <= candidates_retrieved",
            name="ck_run_classifier_health_candidates",
        ),
        UniqueConstraint("run_id", name="uq_run_classifier_health_run"),
        {"schema": "ingest"},
    )

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    run_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True),
        ForeignKey("ingest.ingest_run.id", ondelete="CASCADE"),
        nullable=False,
    )
    stories_scored: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    """The denominator: every story the service scored. Zero-candidate rejections are not in
    it; retrieval health counts those."""
    classifier_rejections: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    candidates_retrieved: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    """Over the stories the classifier kept: the candidates retrieval offered them."""
    candidates_offered: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    """Over the same stories: the ranker's top k the identity link call was offered."""
    soft_breach: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    """The rejection share fell outside the soft band, on a run scoring the minimum."""
    news_model_sha256: Mapped[str | None] = mapped_column(Text, nullable=True)
    ranker_model_sha256: Mapped[str | None] = mapped_column(Text, nullable=True)
    tagger_model_sha256: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )


HOLD_BURST = "burst"
# The two date reasons are `catalog.person_dates`' own names rather than a second spelling of
# them: that module decides both conditions, for this hold and for person resolution's scoring
# feature (D-21), and a reason this table spelled differently from the rule that produces it
# would be a hold whose `reason` column disagreed with why it was held.
HOLD_DECEASED = DECEASED
HOLD_IMPLAUSIBLE_AGE = IMPLAUSIBLE_AGE
HOLD_REASONS = (HOLD_BURST, HOLD_DECEASED, HOLD_IMPLAUSIBLE_AGE)
"""Why a credit attachment is being withheld from carding (D-8, NEU-1370).

Closed, and check-constrained below, for the reason the LLM stage list is: the release rules
differ per reason — `burst` is a statement about *other* rows and can stop being true, while
the two date checks are statements about the person and cannot — so a reason nothing knows how
to release would be a permanent hold nobody notices."""

RELEASE_CLEARED = "cleared"
RELEASE_EXPIRED = "expired"
RELEASE_MANUAL = "manual"
RELEASE_REASONS = (RELEASE_CLEARED, RELEASE_EXPIRED, RELEASE_MANUAL)
"""How an open hold ended. `cleared` — the condition stopped holding, and the credit cards on
the next pass. `expired` — the change aged out of `SWEEP_EVENT_LOOKBACK_DAYS` and will never
be read again, so nothing cards. `manual` — an admin overrode it (§4), and it cards next pass
subject to the ordinary quarantine rules."""


class CreditHold(Base):
    """One credit attachment a sanity check withheld from carding, and how it ended (D-8).

    The log quarantine (NEU-1368) deliberately does not have. That gate needs no state — both
    its conditions are properties of *now*, re-derived from the rolling window on every pass —
    but these checks do, for two reasons it does not share. A burst is a judgement about a set
    of rows rather than about one, so "why was this not carded" is unanswerable from the row
    itself; and a `deceased` hold is exactly the kind a human has to be able to override, which
    needs something to point at.

    **Holds, never discards.** A hold that turns out to be real — a prolific documentary
    producer, a posthumous release — must still publish, so every row here has a release path:
    the condition lifting (`cleared`), a human (`manual`), or the change ageing out of the
    window (`expired`, which publishes nothing because there is nothing left to read).

    A row is **open** while `released_at IS NULL`, and `load_attachment_backlog` reads past
    open rows. Re-included once released `cleared` or `manual`; an `expired` row is never
    re-included, because its change is older than the lookback the backlog reads.
    """

    __tablename__ = "credit_hold"
    __table_args__ = (
        CheckConstraint(
            "reason IN ('burst', 'deceased', 'implausible_age')",
            name="ck_credit_hold_reason",
        ),
        CheckConstraint(
            "release_reason IN ('cleared', 'expired', 'manual')",
            name="ck_credit_hold_release_reason",
        ),
        # Openness is `released_at IS NULL`, and the reason is what a released row is read
        # back by; letting the two disagree would make either one unusable as the filter.
        CheckConstraint(
            "(released_at IS NULL) = (release_reason IS NULL)",
            name="ck_credit_hold_released",
        ),
        # The grain: one row per attachment observation, so re-holding the same change on the
        # next pass updates rather than accumulates. `changed_at` is part of it because a
        # person re-attaching to the same film later is a different beat owed its own hold.
        UniqueConstraint(
            "film_id",
            "person_id",
            "credit_type",
            "changed_at",
            name="uq_credit_hold_change",
        ),
        {"schema": "ingest"},
    )

    id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    film_id: Mapped[UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("catalog.film.id", ondelete="CASCADE"), nullable=False
    )
    person_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("catalog.person.id", ondelete="CASCADE"), nullable=False
    )
    credit_type: Mapped[str] = mapped_column(Text, nullable=False)
    """The seed-grade *role* the held credit carries — `director`, `writer` or `cast` — as
    `catalog.seed_grade.credit_role` derives it, not TMDB's `cast`/`crew` split.

    The role rather than the split because that is the grain the rest of the phase holds an
    attachment at: an actor-director attaching in both capacities on one day is two beats, and
    a hold on one of them must not read as a hold on the other."""
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    """The observation being held — `film_credit_change.changed_at`, copied so this row can be
    aged against the lookback window without joining back to the history."""
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    held_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    released_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    release_reason: Mapped[str | None] = mapped_column(Text, nullable=True)


class SweepCreditsSnapshot(Base):
    """One seed person's credits as the sweep's enumerate phase last read them: a *credits
    snapshot* (CONTEXT.md; spec §4.4, NEU-2651).

    What makes the phase resumable. Its person loop is one TMDB request per seed person, about
    2.4 hours for the whole seed set, and it used to hold every answer in memory until the
    last one arrived, so a run that died partway had saved nothing. Each answer is now kept
    here as it lands, and a rerun inside `SWEEP_ENUMERATE_REUSE_HOURS` reads it back instead of
    asking again. The window is under a day on purpose: tomorrow's sweep finds every row stale
    and walks the whole seed set, which is the discovery cadence ADR-0013 chose.

    Keyed on the person, not on a run, so no rule is needed for which dead run a rerun adopts.
    """

    __tablename__ = "sweep_credits_snapshot"
    __table_args__ = ({"schema": "ingest"},)

    person_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    """As `load_seed_person_ids` returns it. **No foreign key**: a seed can be a person the
    catalog holds no row for (NEU-1124), and a follow can name one too."""
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    """When TMDB answered. Freshness is measured from here."""
    followed: Mapped[bool] = mapped_column(Boolean, nullable=False)
    """Whether `attachments` were built with `followed=True` (D-50). A followed person's
    non-seed credits attach as `followed`, so a snapshot built under the other flag holds the
    wrong attachments, and a person whose flag has changed since is fetched again."""
    attachments: Mapped[list[dict]] = mapped_column(JSONB, nullable=False)
    """`[{"tmdb_id", "title", "role"}, ...]`: the person's `SeedAttachment`s without the
    `person_id` the key already carries. Empty for a person with no undated credit at an
    enumerated role, which is most people, and an empty snapshot is still a reusable answer."""
