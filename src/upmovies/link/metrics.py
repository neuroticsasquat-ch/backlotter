"""Pure scoring functions for the linking/clustering accuracy baseline. No I/O — the
runner feeds these (predicted, expected) pairs and predicted clusters."""

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from itertools import combinations
from uuid import UUID


@dataclass
class LinkMetrics:
    true_positives: int
    false_positives: int
    false_negatives: int
    true_negatives: int
    precision: float
    recall: float
    f1: float


def compute_link_metrics(pairs: Iterable[tuple[int | None, int | None]]) -> LinkMetrics:
    """Each pair is (predicted_tmdb_id, expected_tmdb_id); None means 'no link'. A wrong
    link counts as both a false positive and a false negative; a correct rejection is a
    true negative (precision/recall are about the linking positives)."""
    tp = fp = fn = tn = 0
    for predicted, expected in pairs:
        if predicted is not None and predicted == expected:
            tp += 1
        elif predicted is not None:  # linked, but wrong (or should have been none)
            fp += 1
            if expected is not None:
                fn += 1
        elif expected is not None:  # should have linked, didn't
            fn += 1
        else:  # both None — correct rejection
            tn += 1

    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    return LinkMetrics(tp, fp, fn, tn, precision, recall, f1)


def cluster_purity(
    clusters: Iterable[set[str]], gold_group_by_key: Mapping[str, str | None]
) -> float:
    """Standard cluster purity: for each predicted cluster, credit its majority gold
    group; sum and divide by the number of clustered items."""
    total = correct = 0
    for cluster in clusters:
        if not cluster:
            continue
        counts = Counter(gold_group_by_key.get(key) for key in cluster)
        total += len(cluster)
        correct += max(counts.values())
    return correct / total if total else 0.0


@dataclass
class NewsValueMetrics:
    true_positives: int
    false_positives: int
    false_negatives: int
    true_negatives: int
    precision: float
    recall: float
    leaks_by_category: dict[str, int]


@dataclass
class ClusterMetrics:
    purity: float
    pairwise_precision: float
    pairwise_recall: float
    pairwise_f1: float
    n_items: int
    n_predicted_pairs: int
    n_gold_pairs: int


def _co_pairs(groups: Iterable[Iterable[str]]) -> set[frozenset[str]]:
    """All unordered same-group key pairs across the given groups."""
    pairs: set[frozenset[str]] = set()
    for group in groups:
        for a, b in combinations(sorted(set(group)), 2):
            pairs.add(frozenset((a, b)))
    return pairs


def compute_cluster_metrics(
    predicted_clusters: Iterable[set[str]],
    gold_group_by_key: Mapping[str, str | None],
) -> ClusterMetrics:
    """Score predicted clusters (sets of story keys) against gold event_group slugs.
    Purity catches over-merging; pairwise recall catches over-splitting (the dedup axis).
    Empty pair-sets score 1.0 by convention (no pairs to get wrong)."""
    clusters = [set(c) for c in predicted_clusters]
    purity = cluster_purity(clusters, gold_group_by_key)

    gold_groups: dict[str, set[str]] = {}
    for key, slug in gold_group_by_key.items():
        if slug is not None:
            gold_groups.setdefault(slug, set()).add(key)

    predicted_pairs = _co_pairs(clusters)
    gold_pairs = _co_pairs(gold_groups.values())
    tp = len(predicted_pairs & gold_pairs)
    pp = len(predicted_pairs)
    gp = len(gold_pairs)
    precision = tp / pp if pp else 1.0
    recall = tp / gp if gp else 1.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    n_items = sum(len(c) for c in clusters)
    return ClusterMetrics(purity, precision, recall, f1, n_items, pp, gp)


def compute_news_value_metrics(
    rows: Iterable[tuple[bool, bool | None, str | None]],
) -> NewsValueMetrics:
    """Score the production-news axis over 'about' rows. Each row is
    (linked, is_production_news, exclusion_category); expected-news is True unless
    is_production_news is explicitly False. precision/recall are about the *kept* (linked)
    stories being real news; leaks_by_category counts excluded rows that still linked."""
    tp = fp = fn = tn = 0
    leaks: Counter[str] = Counter()
    for linked, is_news, category in rows:
        expected_news = is_news is not False
        if linked and expected_news:
            tp += 1
        elif linked:  # linked an excluded story — a leak
            fp += 1
            leaks[category or "other"] += 1
        elif expected_news:  # dropped a real-news story
            fn += 1
        else:  # correctly dropped an excluded story
            tn += 1
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    return NewsValueMetrics(tp, fp, fn, tn, precision, recall, dict(leaks))


# --- The event score (NEU-3031 spec § *The event score*) -----------------------------------


@dataclass(frozen=True)
class PublishedEvent:
    """An event an arrangement published over a window: one its replay created, or attached
    one of the window's stories to. `story_urls` holds the window's stories in it only."""

    key: str
    film_id: UUID
    created_at: datetime
    story_urls: frozenset[str]


@dataclass(frozen=True)
class TrueEvent:
    """A set of should-publish stories the labels place in the same event of the same film."""

    key: str
    film_id: UUID
    story_urls: frozenset[str]


@dataclass(frozen=True)
class EventMetrics:
    n_published: int
    n_right: int
    n_true: int
    n_found: int
    precision: float
    recall: float
    f1: float
    # Each right published event's key, mapped to the key of the true event it is right for.
    matches: dict[str, str]


def compute_event_metrics(
    published: Iterable[PublishedEvent], true_events: Iterable[TrueEvent]
) -> EventMetrics | None:
    """Score an arrangement's published events against the window's true events, keyed on
    story URL. Returns None when there are no true events: the score is undefined and the run
    is not judged.

    A published event is **right** for a true event when more than half of its stories belong
    to that true event, it is on the same film, and no other published event holds more of
    that true event's stories; on a tie the earliest-created one is right. Every other
    published event is wrong: a non-news or wrong-film event, a duplicate of a true event
    already matched, a merge of two true events without a majority. A true event is **found**
    when some published event is right for it. With no published events precision is 0."""
    published = list(published)
    true_events = list(true_events)
    _check_partition("published", ((p.key, p.story_urls) for p in published))
    _check_partition("true", ((t.key, t.story_urls) for t in true_events))
    if not true_events:
        return None

    true_by_url = {url: t for t in true_events for url in t.story_urls}
    # How many of each true event's stories each published event holds.
    held: dict[str, dict[str, int]] = {t.key: {} for t in true_events}
    for p in published:
        for true_key, n in Counter(
            true_by_url[url].key for url in p.story_urls if url in true_by_url
        ).items():
            held[true_key][p.key] = n

    by_key = {p.key: p for p in published}
    matches: dict[str, str] = {}
    for t in true_events:
        holders = held[t.key]
        if not holders:
            continue
        most = max(holders.values())
        right = [
            by_key[key]
            for key, n in holders.items()
            if n == most
            and 2 * n > len(by_key[key].story_urls)
            and by_key[key].film_id == t.film_id
        ]
        if right:
            first = min(right, key=lambda p: (p.created_at, p.key))
            matches[first.key] = t.key

    n_right = len(matches)
    precision = n_right / len(published) if published else 0.0
    recall = n_right / len(true_events)
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    return EventMetrics(
        n_published=len(published),
        n_right=n_right,
        n_true=len(true_events),
        n_found=n_right,
        precision=precision,
        recall=recall,
        f1=f1,
        matches=matches,
    )


def _check_partition(side: str, events: Iterable[tuple[str, frozenset[str]]]) -> None:
    """Every event holds at least one story, no story is in two events, and keys are unique:
    a story belongs to one event on either side, so an overlap is a broken input, not a case
    the score has a rule for."""
    keys: set[str] = set()
    seen: set[str] = set()
    for key, urls in events:
        if key in keys:
            raise ValueError(f"two {side} events share the key {key!r}")
        if not urls:
            raise ValueError(f"{side} event {key!r} holds no stories")
        if overlap := seen & urls:
            raise ValueError(f"{side} event {key!r} shares stories with another: {sorted(overlap)}")
        keys.add(key)
        seen |= urls
