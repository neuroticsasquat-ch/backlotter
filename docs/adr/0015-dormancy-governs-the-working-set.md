# Dormancy, keyed on quiescence, governs the ingestion working set

**Status:** accepted

## Context

A dated film ages out of the working set by itself: it releases, `release_date < today`, and
`active_film_clause` drops it. An undated film never does — the clause deliberately keeps
`release_date IS NULL` rows active, and TMDB almost never flips a dead project to `Canceled`.
Dev-hell entries sit at `Planned` indefinitely.

So once the undated-film expansion lands, every film we ever admit stays in the candidate
retrieval index and draws a per-film news query in perpetuity. The working set becomes
monotonically increasing, and the cap saturation the candidate-retrieval spec already predicts
(p90 ~45 candidates at 5× catalog, ~180 at 20×) never gets relief.

The seed set for discovery (ADR-0013) has the same shape: admitted films contribute their own
credits as seed people, which find more films, which contribute more credits.

`active_film_clause` gates three consumers — `link/retrieval/index.py`,
`news/fetcher.py::_film_titles`, and the seed-person query in
`scripts/probe_undated_candidates.py` (the sweep inherits it at M4) — and no public surface.
That makes "leave the working set" and "disappear from the site" separable.

> **Amended 2026-08-10 (NEU-1076).** This paragraph said "exactly two consumers" when the ADR
> was accepted; the probe added the third before the implementation landed. The count was
> never load-bearing — the three cost curves named under *Consequences* always implied it —
> but the implementing ticket asks for the call sites to be verified, so it is recorded here.
> `dormancy_days` is a required argument precisely so a fourth consumer cannot quietly opt out.

## Decision

An undated film goes **dormant** when, for N days, TMDB has recorded no semantic change to it
(no `catalog.film_field_change` row) **and** no story has linked to it. Dormant films leave
`active_film_clause`, and therefore leave the retrieval index, the per-film query list, and the
seed-person query. Any subsequent change or linked story **revives** it automatically — the
predicate is derived, not a stored flag.

**Keyed on quiescence, not age.** A film can be real and quiet for a year; an age rule would
retire it wrongly.

**Dormant is quieter, not free.** Dormant films remain on a reduced-cadence refresh. Detecting
the change that revives a film *requires re-fetching it*, so a dormancy that also stopped the
refresh would be a one-way door with no handle on the other side. N and the dormant refresh
cadence are both set from the discovery probe, not guessed.

**Films are never deleted, and no public surface changes.** The prerelease spec is explicit that
status filtering "is not a pruning mechanism". A dormant film keeps its page and its events.

## Considered alternatives

- **Key dormancy on age since admission.** Simpler and more predictable, but wrong for a
  slow-burn project that is genuinely alive.
- **Delete or archive dormant films.** Rejected: contradicts standing retention policy, and
  throws away events we already published.
- **Hide dormant films from public surfaces too.** Rejected: dormancy exists to control ingestion
  cost, and un-announcing a film we announced is a product regression, not a saving.
- **Stop refreshing dormant films entirely.** Rejected: creates the revival deadlock above.
- **A hard cap on seed-set or index size.** Rejected: an arbitrary constant that discards the
  *newest* or *least popular* entries rather than the *dead* ones.

## Consequences

- Dormancy is load-bearing for **three** independent cost curves: the retrieval index, the
  per-film query list, and the discovery seed set. A large tuned N inflates all three together,
  so the tuning ticket must check all three rather than retrieval alone.
- The refresh set never shrinks to zero, so the sweep's floor cost grows slowly and permanently
  with everything ever admitted.
- Revival latency is bounded by the dormant refresh cadence, not by the daily sweep — a project
  that comes back to life is noticed a cadence-period late.

> **Amended 2026-12-03 (NEU-1118), on measuring N.** Three things in this ADR read differently
> against the data (`docs/measurements/2026-12-03-neu-1118-dormancy-window.md`).
>
> - **A linked story does not revive a dormant film in practice.** The predicate would let it,
>   but a dormant film is outside the retrieval index, the classifier is only offered films from
>   the index, and a rejected story is not retried. A TMDB change, found by the reduced-cadence
>   refresh, is the only way back. So the cost of dormancy in the index is a lost story, where in
>   the seed query and the refresh it is a late detection.
> - **That cost is large at every window the data can test.** At N = 60, cap saturation falls
>   from 55.7% to 4.2% and the seed set halves, and 11.7% of links are lost. The share of quiet
>   films that get a story stops falling by 45 days, so no window in reach is a safe one. What
>   saturation itself costs in links was not measured. N is therefore held at 365 and the
>   cadence at 30, as measured values. The first transitions are due 2027-08-11, and the decision
>   has to be made again before them.
> - **The cost curves are two.** The per-film query list was deleted with Google News ingestion
>   (ADR-0032), leaving the retrieval index and the seed-person query.
>
> The decision above stands. What the measurement puts in question is whether one predicate
> should gate both consumers at one N, and that is left open here.
