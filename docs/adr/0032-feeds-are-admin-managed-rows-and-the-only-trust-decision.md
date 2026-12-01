# ADR-0032 — Feeds are admin-managed rows, and an enabled feed is the only trust decision

**Status:** Accepted 2026-12-01 (bl: Admin-Managed Feeds,
`../specs/bl-admin-managed-feeds-project-spec.md`). Not yet built: nothing changes in
production until that project's tickets land. Supersedes
[ADR-0001](0001-trade-feeds-only-pause-google-news.md): the pause it made reversible is now
permanent, and the source-quality machinery it left running is removed.

## Context

ADR-0001 paused Google News on a trial basis and kept everything needed to resume it: the
flags, the fetch code, the redirect decoder, and the source-quality gate (LLM domain judge,
trust tiers, admin overrides, the Sources page) that existed to triage what Google brought
in. The pause began on 2026-07-15 and Google was never switched back on. The trade feeds
alone have carried the news side of the site since.

That left three costs with nothing behind them. The feed list was a tuple in
`news/feeds.py`, so adding a feed or fixing a moved URL took a deploy. The gate judged and
tiered about eight domains, every one of which an admin had chosen by hand. And the decode
path, two resolve passes and three columns on `news.story`, served a kind of story that no
longer arrives.

## Decision

- **Trade feeds are rows in `news.feed`**, managed from an admin Feeds page. A story carries
  a foreign key to its feed. Nothing reads a feed list from code.
- **Google News ingestion is deleted**, not flagged: the broad queries, the per-film search,
  the redirect decoder, the `resolved_url` / `resolve_state` / `resolve_attempts` / `outlet`
  columns, and the historical Google-sourced stories.
- **The source-quality gate is deleted**: the `source_judge` stage, `news.source_domain`,
  admin overrides, the confidence downgrade for low-tier sources, and the Sources page.
- **An enabled feed is the only trust decision.** Every story comes from a feed an admin
  added, so every story is what the glossary called Tier-A. Disabling a feed is the block
  lever.

## Considered alternatives

- **Keep the gate as a second lever** (a per-domain block beside the per-feed switch).
  Rejected: with one domain per feed the two levers are the same lever, and the gate costs an
  LLM stage, a table, a page and a branch in clustering to keep.
- **A per-feed trust flag**, so a noisier feed could be added for coverage without the power
  to card a beat alone. Rejected for now: no such feed exists, and the flag would have to be
  read by the attachment short-circuit and by clustering. It can be added to the feed row
  when a feed needs it.
- **Keep the Google code dormant behind its flags.** Rejected: four and a half months of the
  trial showed no reason to resume, and the dormant code kept the decoder, the gate and five
  settings alive.
- **Keep the historical Google stories as rejected rows.** Rejected: their URLs are Google
  redirects that nothing can decode once the decoder is gone.

## Consequences

- **This is hard to reverse.** The Google stories and the per-domain verdicts are deleted,
  not archived. Resuming an aggregator source later means rebuilding the decoder and a gate,
  not flipping a flag.
- **Adding a feed is now an editorial act with full weight.** A story from any enabled feed
  may card a beat on its own and release a quarantined credit. There is no second check
  between a feed and the timeline.
- **An event's confidence is the cluster stage's verdict alone.** Nothing downgrades it by
  source. Events downgraded in the past keep the confidence they were given.
- **`source_judge` survives as a name in the cost history.** The check constraints on
  `ingest.llm_call` and `ingest.run_llm_usage` keep allowing it so past rows stand; the
  gateway no longer offers it.
- **A feeds run with no enabled feed fails.** The list can now be emptied from a web page,
  so an empty list is reported as a misconfiguration and not as a quiet day.
