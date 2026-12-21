# ADR-0033 — A rule may reject a story; only the model links one

**Status:** Accepted 2026-12-11 (bl: Rule Verdicts, M1 gate, NEU-2950,
`../specs/bl-rule-verdicts-project-spec.md` §4.7). The numbers are in
[`2026-12-11-neu-2950-rule-verdicts.md`](../measurements/2026-12-11-neu-2950-rule-verdicts.md).
**Not yet built:** nothing changes in production until the reject side has been stored,
shadowed and cut over (M2, M3). Until then every link verdict past the zero-candidate
rejection is still the model's.

**Note, 2026-12-13 (NEU-3031):** a spike re-tests both closed sides, a non-model decider
linking a story and NER, on an end-to-end event score instead of the per-side bars below. It
does so by Tom's decision, setting aside the conditions under *Re-opening a closed side*. This
ADR stays the decision in force until that result is read (NEU-3038), which will add its
outcome here. Spec: `../specs/NEU-3031-end-to-end-split-spike.md`.

**Note, 2026-12-14 (NEU-3038):** the hold-out was read once, against Tom's rulings
(2026-12-07 to 2026-12-14, 1,791 stories, 72 true events). By the spike's adoption rule the
arrangement to adopt is `identity>cluster-news`: a news-value classifier and a ranker before
an identity-only link call on DeepSeek, with news value judged by the cluster call on Opus.
Its lowest run scored event F1 0.735 against `today`'s mean 0.546, at the same recall, and it
projects $15.43 a month against $18.37. This ADR stays in force: superseding its link-side
decision belongs to the ticket that ships it, NEU-3047. Numbers:
[`2026-12-14-neu-3038-end-to-end.md`](../measurements/2026-12-14-neu-3038-end-to-end.md).

**Superseded in part, 2026-12-14 (NEU-3047):** with `LINK_ARRANGEMENT=identity>cluster-news`
the link-side decision is replaced by
[ADR-0035](0035-a-classifier-rejects-the-model-judges-identity-the-cluster-call-judges-news.md):
a news-value classifier rejects before the model, and the link call judges identity alone.
The reject side stands, and `on` is refused with that arrangement.

**Note, 2026-12-16 (NEU-2958): the reject side is not cut over.** Its shadow window opened on
2026-12-11 (NEU-2955) and ended when production switched to `identity>cluster-news` on
2026-12-15 at 00:01 UTC. That was under four days, short of RV-10's 14 consecutive daily runs, so
the bars were never scored. Shadow still runs, but it now compares the rule with an identity-only
verdict, so runs after the switch do not count toward RV-10 (NEU-3047 spec, D-3047.11). The window
is not re-planned, because the saving is gone. The news classifier already rejects about half
the stories before any model call. The link stage that a rule rejection would skip is projected
at $0.11 a month under the new arrangement, against $2.43 under `today`
([`2026-12-14-neu-3038-end-to-end.md`](../measurements/2026-12-14-neu-3038-end-to-end.md)).
`LINK_RULE_REJECT_MODE` stays `shadow`, which keeps the record and changes no outcome. M3's
reject-side cutover is closed. If production goes back to `LINK_ARRANGEMENT=today`, the reject
side needs a fresh 14-run shadow window before anyone sets it to `on`.

## Context

The link stage sends every story with a candidate set to the model. The project asked how
many of those link verdicts a deterministic rule could reach, so that a verdict can be
reproduced and inspected (RV-1). Cost is not the argument: all four LLM stages together cost
about $4 a month.

M1 tested a string-matching rule in `src/upmovies/link/rule.py`. The rule was tuned on weeks
1–9 of a 13-week production window and frozen at `2d52f4b` (NEU-2949). It was then run once
over the 4 held-out weeks, 2026-11-09 to 2026-12-07: 6,906 stories. The user ruled by hand on
all 23 stories where the rule and the model disagreed. The two sides of the rule are scored
and decided independently (RV-2, RV-9). The bars were set before the data was read (RV-8).

| side | figure | hold-out, adjudicated | bar | |
|---|---|---|---|---|
| reject | link survival | 0.997 (614/616) | ≥ 0.99 | pass |
| reject | coverage | 0.599 (3767/6290) | ≥ 0.50 | pass |
| link | full precision | 0.929 (156/168) | ≥ 0.98 | fail |
| link | coverage | 0.253 (156/616) | ≥ 0.50 | fail |
| — | decided share | 0.570 (3937/6906) | reported | |

The NER milestone had its own gate (RV-13): at least 25 of 100 sampled undecided stories
judged decidable with person and organisation spans. **17 were.**

## Decision

- **The reject side is built.** A rule rejection (`no-candidates`, `no-credible-mention`) is
  stored, run in shadow and, if shadow holds the same bars, cut over behind its own flag. This
  is M2 (NEU-2951–2955) and M3's reject-side tickets (NEU-2956, NEU-2957, NEU-2958).
- **The link side is closed.** A rule link never skips the model, and no link-side flag is
  built. NEU-2959 (*Cut over the link side*) is cancelled. `quoted-title+person` stays in
  `rule.py` as the frozen rule's link half. The pipeline does not act on it. Whether M2's
  shadow record keeps it, for information only, is for NEU-2951 and NEU-2952 to decide.
- **The NER milestone does not open.** M4 (NEU-2960–2962) is cancelled.

On the hold-out, 3,769 of 6,906 link verdicts (55%) could be reached without the model,
and every one of them is a rejection.

## Considered alternatives

- **Pass the link side on its identity precision.** Rejected. RV-3 gates the link side on
  the full verdict, identity and news value together. Coverage fails whatever the precision:
  the rule links 168 stories, so even if all were right, coverage would be 0.273.
- **Fix the rule and read the hold-out again.** Rejected. The obvious fix stops a numbered
  sequel's title from matching its predecessor, which caused 8 of the 12 wrong links. A rule
  change after the hold-out is read voids the result (spec §4.3). It would not lift coverage
  in any case.
- **Open NER anyway, on the 17.** Rejected. The bar was set before the sample was read, so
  it could not be tuned to the result. Below it, NER would decide too few stories to justify
  an ML runtime and its own Prefect image (RV-14).

## Re-opening a closed side

- **Link side.** A changed rule cannot re-open it. Re-opening needs a new link signal that
  can plausibly carry coverage past 0.50, such as wider credits in the index or a
  production-company match. That signal is tuned on fresh weeks (after 2026-12-07) and judged
  on a fresh, fully adjudicated hold-out against the same bars. A precision-only change,
  such as handling sequel numerals, is not enough.
- **NER.** A fresh 100-story undecided sample, from weeks after 2026-12-07, with at least
  25 judged decidable with spans. The rule's undecided set would first have to change,
  for example after a catalog or credits change. Re-asking the same question of the same
  population is not grounds.
- **The reject side, if shadow fails.** RV-10 already covers this. A side that misses its
  bars over its 14 shadow runs is not cut over. It is re-measured before anyone argues for it
  again.

## Consequences

- Rule verdicts are a filter in front of the model, never a substitute for it on the link
  side. Every linked story is still a model verdict. Every timeline event therefore still
  rests on a model link.
- The reject side passed on 616 true links with 2 lost, where the bar allowed 6. Shadow and
  the standing audit sample (RV-10, RV-11) are what keep checking that margin once it runs
  on live traffic.
- The rulings are in `tests/fixtures/link/rule_verdict_rulings.json`. With the frozen commit
  and a refresh of the same date, they reproduce every figure above.
