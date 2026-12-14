# More taggers and TMDB people signals, before the hold-out — 2026-12-14

> NEU-3039, spec `docs/specs/NEU-3039-more-taggers-and-tmdb-people-signals.md`, which amends
> `docs/specs/NEU-3031-end-to-end-split-spike.md`. Builds on
> `2026-12-13-neu-3037-exploration.md`. Everything is measured on the fixture and on the four
> training weeks, 2026-11-09 to 2026-12-07. No story fetched on or after 2026-12-07 (the
> hold-out, D-3031.3) was read: no command below passes the hold-out flag, and the replay and
> the exports refuse a window that reaches it.
>
> - **Date:** 2026-12-13 to 2026-12-14, in the dev containers, against the local copy of
>   production (last ingest run 2026-12-11 01:00 UTC). No `task db:refresh` during this ticket.
> - **Effort:** unset on every Claude call, as in NEU-3037.
> - **Data:** exports, labels, tags, fine-tuned models and model outputs are under the
>   gitignored `spike-data/`, the replays under `replays/3039/`. None is committed: they hold
>   story text.
> - **These are model labels.** Every training-week figure is scored against Sonnet 5.5's
>   labels, revised by the people source's finds (D-3039.8). None is evidence for NEU-3038's
>   verdict.

## Outcome

- **Credits are rewound.** Each story now sees a film's director, writers and top-5 billed cast
  as TMDB held them on the story's day, in the export and in the replay (D-3039.1). Those are
  the only credits with a history; no other credit is read (§ *The rewind*). Rewinding changes the credits
  the replay shows for 129 films over the exploration week, and 37 should-publish training stories
  name an actor TMDB credited only after the story ran (§ *The rewind*).
- **The best tagger is GLiNER news, fine-tuned on the Haiku-labelled archive:** fixture title
  recall 0.880, training 0.847, 1.09 spans per story. GLiNER multi on the same archive scores
  0.888, but within 0.01 the tagger with fewer spans wins (D-3039.5). Every archive fine-tune
  beats its history-only fine-tune. The best still trails the 0.932 ceiling by 0.051.
- **Title swapping hurt.** It was triggered (the best history-only tagger trailed the ceiling
  by 0.055) and cut GLiNER multi's fixture recall from 0.876 to 0.837.
- **Both span steps still fail the 0.99 survival bar** with the best tagger: the no-span
  rejecter keeps 0.963 of should-publish training stories, span-pruning 0.835. Neither was
  replayed.
- **The people features help the ranker.** Recall at 1 rises from 0.971 to 0.982 on the
  fixture and from 0.960 to 0.975 on the training weeks, and `k` falls from 3 to 2.
- **The people source qualified:** 6 finds against a bar of 4. Its arrangement scores below
  the one it extends (event F1 0.677 against 0.694) and costs more.
- **The identity decider reached no cut-off.** Its best precision is 0.956 on the fixture and
  0.907 on the training weeks, under the 0.98 bar. It was not replayed.
- **Only seed-grade credits are read.** A first pass also read producers, composers and cast
  below 5th, which have no history and so leak future credits. It was redone on seed-grade
  credits alone; the ranker held its recall and every figure here is from the redo.
- **The shortlist, confirmed by Tom on 2026-12-14** (§ *The shortlist*): `news-ranker-haiku`,
  `identity>cluster-news-sonnet`, `gate>link-haiku`, `news-ranker-hint` and
  `identity>cluster-news`, each $6.54–$14.94 a month. D-3039.13 proposed
  `identity>cluster-news-people` for slot 5; Tom put its parent there instead, so the people
  source does not go to the hold-out.
- **Spend: $6.81 of this ticket's $20; the spike's total is $50.81 of $120** (§ *Spend*).

## The rewind (D-3039.1)

`scripts/replay_arrangement.py` rebuilds each indexed film's director and top-billed cast as
they stood at the replay day's cut, from `catalog.film_credit_change`
(`with_credits_rewound`, `credits_at`); `scripts/spike_export.py credits` writes the same
rewound credits, with character and billing, plus companies and collection, keyed by film and
day, to `spike-data/credits.jsonl` (12,033 film states). The ranker and the people source read
that file.

- **Only seed-grade credits are exported:** director, writers (Writer, Screenplay) and the
  top-5 billed cast (`catalog.seed_grade`). `catalog.film_credit_change` records only those,
  so no other credit can be rewound. A first export also wrote producers, composers and cast
  below 5th as TMDB holds them today. That leaked future credits, as D-3039.1 forbids, and the
  review caught it. Re-fitted on seed-grade credits alone, the people ranker scores the same
  (recall at 1: 0.982 and 0.975, against 0.982 and 0.972 with the leaky credits) and keeps
  k = 2. Every figure in this doc is from the seed-grade export; the leaky runs are kept under
  `spike-data/leaky/` and `replays/3039-leaky/`. The ranker's producer and composer features
  are therefore zero (but for one producer credit the change history restores), and
  `named_cast_beyond` covers only the 4th and 5th billed.

- **Unit tests:** `tests/unit/scripts/test_replay_arrangement.py` →
  `test_a_credit_added_after_the_cut_is_absent_at_it`,
  `test_a_credit_removed_after_the_cut_returns_with_no_character_and_no_billing`,
  `test_a_change_before_the_cut_leaves_todays_credit_as_it_is`,
  `test_a_crew_credit_is_keyed_on_its_job` and
  `test_the_rewound_index_shows_the_credits_of_the_cut_and_names_the_films_it_changed`;
  `ml/tests/test_people.py` → `test_a_film_is_read_as_its_credits_stood_on_that_day`.
- **A named casting story.** Variety, 2026-11-17, "Robert Pattinson Is Officially James Bond:
  Meet the New 007 Actor". In `credits.jsonl`, *Untitled James Bond Film* (TMDB 1184696) has
  no cast from 2026-11-09 to 2026-11-17 and Robert Pattinson from 2026-11-18; Denis
  Villeneuve directs throughout. NEU-3037's `training.jsonl`, which is not rewound, shows
  Pattinson on the film's candidate row for that story.
- **37 should-publish training stories** name an actor TMDB credited to their film only after
  the story's day, among them stories on *Captivated* (Isla Fisher, Blake Ritson), *The
  Traveler* (Chris Pratt) and *Bluefly* (Michael Chiklis).
- **In the replay,** 129 films' credits differ from today's on at least one day of the
  exploration week. `today` replayed with the rewind scores event F1 0.601 against NEU-3037's
  0.581 on the same revised labels; its link verdicts match production's on 1,691 of 1,765
  stories.

## Taggers (D-3039.2 to D-3039.5, D-3039.14, D-3039.16)

Title recall is NEU-3037's: of the stories about an offered film, the share where a tagged
span names that film's title or an alternative title (`span_matches`). The fixture's
population is its 526 hand-labelled `about` stories whose film was offered; the training
weeks', 399 should-publish stories (`training.tagset.jsonl`, NEU-3037's labels). Title recall
was tagged on the host's GPU (MPS); **CPU seconds per 1,000 stories and peak memory were
measured in the `ml` container on CPU**, one run at a time with nothing else running, on the
1,000 stories of `training.tagset.jsonl` (`python -m spike_ml tag … --device cpu`). The CPU
figure is process CPU time over all threads, with the container's 14 cores; wall time is
the same 1,000 stories' tagging alone, model loading excluded.

**Training:** *shipped* is the model as published; *history* the history-only fine-tune (D-3039.3, D-3039.4); *archive* the Haiku-labelled archive (D-3039.16).

| Tagger | Training | Fixture recall | Spans / story | Training recall | Spans / story | CPU s / 1,000 | Wall s / 1,000 | Peak MB |
|---|---|---|---|---|---|---|---|---|
| GLiNER multi | archive | 0.888 | 1.12 | 0.855 | 1.55 | 920 | 101 | 3,086 |
| GLiNER medium | archive | 0.882 | 1.11 | 0.847 | 1.52 | 747 | 71 | 2,276 |
| **GLiNER news** | archive | **0.880** | 1.09 | 0.847 | 1.52 | 765 | 78 | 2,275 |
| GLiNER multi | history | 0.876 | 1.09 | 0.852 | 1.10 | 951 | 105 | 3,085 |
| GLiNER medium | history | 0.861 | 1.07 | 0.857 | 1.08 | 842 | 98 | 2,277 |
| GLiNER news | history | 0.859 | 1.06 | 0.855 | 1.07 | 811 | 92 | 2,274 |
| ModernGLiNER | history | 0.856 | 0.98 | 0.840 | 0.99 | 2,292 | 220 | 5,005 |
| GLiNER large | history | 0.846 | 1.01 | 0.847 | 1.04 | 2,122 | 205 | 4,403 |
| NuNER Zero `numind/NuNER_Zero` | shipped | 0.844 | 1.27 | 0.845 | 2.11 | 1,944 | 200 | 4,776 |
| DeBERTa `microsoft/deberta-v3-base`, BIO | history | 0.840 | 1.04 | 0.840 | 1.07 | 602 | 58 | 2,153 |
| GLiNER multi | history + title-swapped | 0.837 | 1.10 | 0.837 | 1.06 | 939 | 109 | 3,084 |
| GLiNER medium `urchade/gliner_medium-v2.1` | shipped | 0.781 | 1.16 | 0.840 | 1.39 | 779 | 88 | 2,601 |
| Flair `flair/ner-english-ontonotes-large`, `WORK_OF_ART` | shipped | 0.781 | 1.28 | 0.842 | 2.25 | 4,881 | 417 | 7,533 |
| GLiNER large `urchade/gliner_large-v2.1` | shipped | 0.778 | 1.07 | 0.837 | 1.28 | 2,040 | 201 | 4,410 |
| GLiNER multi `urchade/gliner_multi-v2.1` | shipped | 0.776 | 1.20 | 0.837 | 1.85 | 899 | 99 | 3,790 |
| GLiNER news `EmergentMethods/gliner_medium_news-v2.1` | shipped | 0.768 | 1.17 | 0.825 | 1.73 | 782 | 88 | 2,601 |
| ModernGLiNER `knowledgator/modern-gliner-bi-large-v1.0` | shipped | 0.743 | 0.95 | 0.772 | 1.60 | 2,246 | 216 | 5,012 |
| spaCy `en_core_web_trf`, `WORK_OF_ART` | shipped | 0.625 | 1.02 | 0.822 | 2.05 | 611 | 61 | 2,987 |
| NuNER Zero | history | 0.272 | 0.34 | 0.201 | 0.25 | 1,958 | 224 | 4,428 |
| GLiNER medium, NEU-3037's fine-tune (trained on 370 training-week stories too) | NEU-3037 | 0.856 | 1.09 | — | — | — | — | — |
| Haiku 5.5 (NEU-3037's ceiling) | — | 0.888 | 1.04 | 0.832 | 1.34 | — | — | — |
| Every run of words (ceiling, D-3039.14) | — | 0.932 | — | 0.882 | — | — | — | — |

- **Model ids.** Every id D-3039.2 names loaded. The newer-encoder GLiNER is
  `knowledgator/modern-gliner-bi-large-v1.0`, a ModernBERT bi-encoder; the news GLiNER is
  `EmergentMethods/gliner_medium_news-v2.1`; Flair is `flair/ner-english-ontonotes-large`,
  `WORK_OF_ART`. GLiNER-family taggers ask for "film title" at threshold 0.5; NuNER Zero
  merges adjacent tokens into spans, as its card says.
- **History-only fine-tunes** (D-3039.3, D-3039.4): 1,807 examples from production's linked
  stories fetched before 2026-11-09, 3 epochs, NEU-3037's recipe (learning rate 5e-6, 1e-5 for
  the span head, focal loss; DeBERTa: Hugging Face token-classification defaults, 2e-5), on
  the host's GPU. 678 steps each; 206 s (DeBERTa) to 891 s (GLiNER large).
- **Fine-tuning broke NuNER Zero:** 0.272 on the fixture, 0.34 spans per story. GLiNER's span
  recipe on NuNER's token-level head leaves it tagging almost nothing. One run, no tuning, as
  D-3039.3 says; it is reported and not pursued.
- **The title-swapped fine-tune was triggered** (D-3039.14): the best history-only tagger,
  GLiNER multi at 0.876, trailed the ceiling by 0.055, over 0.03. GLiNER multi from its
  shipped checkpoint, on the 1,807 history examples plus 4 swapped copies of each (7,228; 9,035
  in all; titles drawn from 10,189 catalog films the fixture's and training weeks' labels never
  name), 3,390 steps, 37 min. It scores 0.837, below the history-only run.
- **The trigger was read after the history-only round,** before the archive round, since the
  swap and archive runs were trained in one sitting. The final best tagger (below) trails the
  ceiling by 0.051, also over 0.03, so reading it after both rounds triggers the same run.
- **The archive fine-tunes** (D-3039.16) took the three best history-only taggers: GLiNER
  multi, GLiNER medium and GLiNER news. The archive is 30,520 stories fetched before
  2026-11-09, less the fixture's; Haiku 5.5 labelled their titles for **$1.53**. The examples
  are the 12,289 stories with a span found in the text and 12,289 of the 18,182 without one,
  drawn with a fixed seed (0, `archive_examples`' default): 24,578 in all (49 stories had a Haiku title not in their text). 3
  epochs, not cut to 1: 9,219 steps, 68–87 min each. All three beat their history-only rows on
  the fixture, by 0.011 to 0.021.
- **The best tagger** (D-3039.5) is **GLiNER news, archive-trained**
  (`spike-data/ft/gliner-news-archive`). GLiNER multi archive-trained has the highest fixture
  recall, 0.888; GLiNER medium (0.882) and GLiNER news (0.880) archive-trained are within
  0.01 of it, and GLiNER news tags the fewest spans per story of the three (1.09).
- **The ceiling** tags every run of words: 0.932 on the fixture (490 of 526), 0.882 on the
  training weeks (352 of 399). The best tagger trails it by 0.051 and 0.035. The archive
  training is Haiku's, and Haiku's own recall is 0.888 and 0.832: GLiNER multi archive-trained
  matches Haiku on the fixture and beats it on the training weeks.

**The span steps with the best tagger** (D-3039.10), on the training weeks' rule-undecided
queue (3,254 stories, 405 should-publish on the revised labels; `spike_score.py steps`):

| Step | Should-publish kept | Bar | NEU-3037 (GLiNER as shipped) |
|---|---|---|---|
| No tagged title span | 0.963 | **fails** | 0.965 |
| Span-prune: only films a span names (film kept) | 0.835 | **fails** | 0.840 |

Neither is replayed. The no-span rejecter would now take 0.148 of the rest of the queue from
the model, against 0.240 with GLiNER as shipped: the better tagger tags more stories, not more
of the should-publish ones. The untracked-film hint and the ranker's span feature read the best
tagger's spans.

## Ranker (D-3039.6)

Logistic regression, scored out of fold as in NEU-3037, on rewound credits and the best
tagger's spans (`python -m spike_ml rank --credits … --people`). The baseline is NEU-3037's 12
features refitted on the same rewound rows. Recall at k is the share of should-publish stories
whose film is in the ranker's top k, over the stories whose film was offered (277 on the
fixture, 399 on the training weeks).

| k | Fixture: 12 features | Fixture: + people | Training: 12 features | Training: + people |
|---|---|---|---|---|
| 1 | 0.971 | **0.982** | 0.960 | **0.975** |
| 2 | 0.989 | **0.993** | 0.993 | **0.995** |
| 3 | 0.993 | 0.996 | 0.995 | 0.998 |
| 5 | 0.996 | 0.996 | 0.995 | 0.998 |

- **k = 2** with the people features: the smallest k keeping 0.99 on both populations. It was
  3 for the refitted baseline and for NEU-3037. `RANKER_K` is now 2, so the shortlisted
  arrangements offer the model 2 films where NEU-3037's offered 3.
- **k is read over the stories whose film was offered.** On the revised labels 6 of the 405
  should-publish training stories are the people source's finds, whose film retrieval never
  offered, so no k over retrieved candidates can keep more than 399 of 405 (0.985). Counted
  over all 405, the top 2 keep 0.980 (`spike-data/steps-best.json`).
- Recall at 1 improved, so no gradient-boosted model was tried.
- **Coefficients** (standardized features, `spike-data/rank/people.report.json`):

| Feature | Coef. | Feature | Coef. |
|---|---|---|---|
| `span_names_it` | 4.192 | `title_words_named` | 1.232 |
| `person_named` | 3.820 | `surname_only` | −1.171 |
| `placeholder` | 3.188 | `named_cast_top` | 1.081 |
| `people_named` | 3.113 | `collection_fuzzy` | 0.884 |
| `placeholder_subject` | 2.953 | `title_in_dek` | −0.820 |
| `collection_named` | 2.877 | `people_weighted` | −0.580 |
| `company_named` | 2.752 | `top_3` | −0.405 |
| `character_named` | 2.240 | `year_named` | 0.223 |
| `log_candidates` | −1.939 | `retrieval_score` | −0.162 |
| `inverse_rank` | 1.846 | `named_cast_beyond` | 0.118 |
| `named_director` | 1.681 | `fuzzy_person` | −0.092 |
| `named_writer` | −1.441 | `named_producer` | 0.001 |
| `title_in_headline` | 1.347 | `named_composer` | 0.000 |

  The baseline's coefficients are in `spike-data/rank/base.report.json`.

## People source (D-3039.7, D-3039.8)

`python -m spike_ml people`: a story's text is matched against the full names of everyone
credited on the story's day (rewound, seed-grade credits). A film scores, over the people
named, their credit kind's weight (director 3, top-3 billed cast and writer 2, 4th and 5th
billed 1) divided by the log of how many films credit them. Films scoring at least 1.5 are
offered, at most the top 2. It never reads a title. The cut and the top were tuned on pools 1
and 2 only.

| Pool | Stories | Recall |
|---|---|---|
| 1. The fixture's hand-labelled retrieval misses | 12 | 9 offered (0.75) |
| 2. No-title should-publish training stories | 47 | 26 offered by the source alone (0.55) |
| 3. Production news with no film | 238 | 80 with a film added; Sonnet relabelled them, **6 finds** |

- **No-title count: 47**, not the spec's 54. It is the training stories whose film's title
  `span_matches` finds nowhere in the text, the matcher the ceiling uses, and agrees with the
  ceiling's 352 of 399. The spec's 54 came from another title search, not reproduced here.
- **Pool 3 has 238 stories**, not the spec's 232. The difference was not traced.
- **The finds** are the Thomas Crown Affair remake, Steve Miner's *Friday the 13th*, *The
  Cell*, *Confessions* (Alexander Skarsgård) and two Denzel Washington stories. One is
  doubtful: Sonnet linked the *Friday the 13th* story to *Untitled Saw Film*. Without it there
  are 5, still over the bar. *Confessions* is new with the seed-grade credits: 12 pool-3
  stories' added films changed, and those 12 were relabelled ($0.11); the other 68 keep their
  labels.
- **It qualified** (4 or more finds). The finds joined the training labels
  (`training.labels.3039.jsonl`, 405 should-publish), `spike_label.py events` grouped the
  first five ($0.01; `training.events.3039.jsonl`) and *Confessions*, its film's only
  should-publish story, is a one-story event, and every training-week score here reads the revised
  labels, `today`'s and NEU-3037's re-scored runs included.
- **It adds 0.394 films per story and offers 0.565** over the training weeks. With its films
  in the candidates, the refitted ranker keeps the should-publish film at k = 2 for 0.980 of
  405 training stories, so its arrangement cuts at k = 3 (`PEOPLE_RANKER_K`), where it keeps
  0.993 (`spike-data/rank/people-source.report.json`).
- **D-3039.8 and D-3039.11 differ** on how the source reaches the arrangements. D-3039.8 adds
  its films to *each* replayed arrangement; D-3039.11 replays *its candidate set* as one new
  arrangement. The replays follow D-3039.11: slots 1–4 below do not read the source. **Tom
  ruled on 2026-12-14 that D-3039.11 stands:** the source's one arrangement lost to its parent,
  so the source is dropped and nothing is re-run.

## Identity decider (D-3039.9)

`spike_score.py identity`, on the people ranker's out-of-fold scores, over the stories the
identity call would see (behind the news classifier): 633 on the fixture, 2,053 on the
training weeks. A story labelled about no film counts as wrong.

| Population | Best precision | Its coverage | Coverage at precision ≥ 0.90 |
|---|---|---|---|
| Fixture | 0.956 | 0.434 | 0.738 |
| Training weeks | 0.907 | 0.120 | 0.120 |

The curve, as cut-off: precision (coverage):

| Population | Points, highest cut-off first |
|---|---|
| Fixture | 1.0000: 0.956 (0.434) · 0.9998: 0.920 (0.671) · 0.9994: 0.909 (0.727) · 0.9963: 0.868 (0.803) · 0.0834: 0.751 (0.997) |
| Training weeks | 1.0000: 0.907 (0.120) · 0.9979: 0.793 (0.329) · 0.9858: 0.697 (0.412) · 0.7790: 0.549 (0.568) · 0.0108: 0.326 (0.995) |

**No cut-off reaches 0.98 on either population**, so there is no cut-off and no arrangement:
`ranker-identity>cluster-news` was not replayed. Even at the ranker's most confident, the top film is
wrong for about 1 in 23 fixture stories and 1 in 11 training stories. A story about no film
counts as wrong, and a ranker over the candidates has no way to say a story is about none. Every 40th point is in `spike-data/identity-best.json`. The cut-off is read
across both curves at every score either holds (`joint_cutoff`).
The decider stays in the harness (`identity_cutoff`), tested, for a ticket that pairs it with
a news-value or about-a-film signal.

## Arrangements (D-3039.11)

The exploration week, 2026-11-30 to 2026-12-07 (1,794 stories, 115 should-publish, 69 true
events on the revised labels), replayed with rewound credits, the best tagger's spans and the
people ranker at k = 2, and scored by `scripts/spike_score.py replay` against `today` on the
same week. Each NEU-3037 run is re-scored on the revised labels beneath it, so the only
differences are the rewind, the ranker and the tagger. Columns as in NEU-3037.

| Arrangement | Event P | Event R | Event F1 | Story P | Story R | Stories offered | Candidates offered | Spent | Uncached | Anthropic / month |
|---|---|---|---|---|---|---|---|---|---|---|
| `today` | 0.500 | 0.754 | 0.601 | 0.548 | 0.800 | 1794 | 73,325 | $0.80 | $2.94 | $15.94 |
| ↳ NEU-3037's run | 0.473 | 0.754 | 0.581 | 0.505 | 0.800 | 1794 | 73,325 | $2.98 | $2.98 | $15.94 |
| `news-ranker-haiku` | 0.878 | 0.522 | 0.654 | 0.931 | 0.591 | 933 | 1,866 | $0.07 | $1.33 | $8.68 |
| ↳ NEU-3037's run | 0.930 | 0.580 | 0.714 | 0.961 | 0.643 | 933 | 2,799 | $0.35 | $1.34 | $8.57 |
| `identity>cluster-news` | 0.782 | 0.623 | 0.694 | 0.812 | 0.678 | 933 | 1,866 | $0.24 | $2.27 | $14.94 |
| ↳ NEU-3037's run | 0.789 | 0.652 | 0.714 | 0.792 | 0.696 | 933 | 2,799 | $2.27 | $2.32 | $14.98 |
| `identity>cluster-news-sonnet` | 0.667 | 0.667 | 0.667 | 0.672 | 0.713 | 933 | 1,866 | $0.07 | $1.02 | $6.54 |
| ↳ NEU-3037's run | 0.671 | 0.681 | 0.676 | 0.677 | 0.730 | 933 | 2,799 | $0.98 | $1.03 | $6.49 |
| `gate>link-haiku` | 0.837 | 0.522 | 0.643 | 0.920 | 0.600 | 220 | 440 | $0.00 | $1.29 | $8.38 |
| ↳ NEU-3037's run | 0.822 | 0.536 | 0.649 | 0.909 | 0.609 | 219 | 657 | $0.46 | $1.28 | $8.12 |
| `news-ranker-hint` | 0.598 | 0.710 | 0.649 | 0.664 | 0.739 | 933 | 1,866 | $0.11 | $1.88 | $12.27 |
| ↳ NEU-3037's run | 0.557 | 0.710 | 0.624 | 0.626 | 0.756 | 933 | 2,799 | $0.68 | $1.96 | $12.58 |
| `identity>cluster-news-people` | 0.721 | 0.638 | 0.677 | 0.759 | 0.713 | 933 | 2,799 | $0.23 | $2.52 | $16.64 |
| `ranker-identity>cluster-news` | not replayed: no cut-off reaches 0.98 (D-3039.9) | | | | | | | | | |
| `no-span` | not replayed: the rejecter keeps 0.963 of should-publish stories | | | | | | | | | |
| `span` | not replayed: span-pruning keeps the film for 0.835 | | | | | | | | | |

- **NEU-3037's figures above differ from its doc** because they are re-scored on the revised
  labels (69 true events, not 68).
- **The week is small.** One event moves recall by 0.014; F1 differences under about 0.03 are
  noise.
- **`news-ranker-haiku` lost the most:** event F1 0.714 to 0.654, recall 0.580 to 0.522 (four
  events) and precision 0.930 to 0.878. Its link call sees 2 films, not 3, and its ranker reads
  rewound credits; which of the two cost the events was not separated. It is the largest move
  in the table, past the noise.
- **The rewind and the hint help the DeepSeek link call's precision:** `today` 0.473 to 0.500,
  `news-ranker-hint` 0.557 to 0.598, at the same event recall.
- **`identity>cluster-news-people`** is `identity>cluster-news` with the people source's films
  added before its refitted ranker, at k = 3. It offers 3 films where its parent offers 2,
  finds one more event (recall 0.638 against 0.623) at lower precision (0.721 against 0.782),
  and costs $1.70 a month more.
- **Both rounds are kept.** The replays first ran on the leaky credits export
  (`replays/3039-leaky/`). The rerun on seed-grade credits moved event F1 by 0.004 to 0.018
  per arrangement, within the week's noise, and left the shortlist the same.

## The shortlist (confirmed 2026-12-14)

One slot per idea (D-3039.13). Within an idea the highest event F1 wins, and within 0.03 the
lower projected cost. Every one projects under the $139 Anthropic headroom (D-3031.13). Slot 5
is Tom's ruling, not the rule's pick (below).

| # | Idea | Arrangement | Event F1 (P / R) | Anthropic / month | Why it wins its slot |
|---|---|---|---|---|---|
| 1 | The fused call on Haiku 5.5 behind the pre-model steps | `news-ranker-haiku` | 0.654 (0.878 / 0.522) | $8.68 | the only one replayed |
| 2 | News value judged by the cluster call | `identity>cluster-news-sonnet` | 0.667 (0.667 / 0.667) | $6.54 | within 0.03 of `identity>cluster-news` (0.694, $14.94) and $8.40 cheaper |
| 3 | A news gate before an identity-only link call | `gate>link-haiku` | 0.643 (0.837 / 0.522) | $8.38 | the only one replayed |
| 4 | No Claude call in the link stage | `news-ranker-hint` | 0.649 (0.598 / 0.710) | $12.27 | the only one replayed |
| 5 | The best new idea from this ticket | `identity>cluster-news` | 0.694 (0.782 / 0.623) | $14.94 | Tom's ruling: beats the rule's pick, `identity>cluster-news-people` (0.677, $16.64), on F1 and cost |

- **Slot 5 was ruled by Tom on 2026-12-14.** D-3039.13 gives the slot to this ticket's only
  new arrangement, `identity>cluster-news-people`. It is beaten on F1 and cost by its parent,
  `identity>cluster-news`, which lost slot 2 to its Sonnet variant only on cost. Tom put the
  parent in slot 5, at this ticket's ranker (k = 2, rewound credits); the people source does
  not go to the hold-out.
- **Slot 2 changed** from NEU-3037's `identity>cluster-news` to its Sonnet variant, by the
  within-0.03 cost rule.

**Exact configuration.** Each arrangement is a row of `EXPLORED` or `EXPLORED_3039` in
`scripts/replay_arrangement.py`, at the commit that adds this doc, built with
`dataclasses.replace` from `TODAY`; every value not listed is `TODAY`'s (batch 10, floor 0.7,
threshold 0.5, limit 47, attach limit 25, cluster `max_tokens` 8192, dedup, release-change and
confirm windows 14 days, recency 4 days, reject rule as production ran it). Effort is unset on
every Claude call. Credits are rewound in every arrangement.

| | Pre-model steps | Link call | Gate | Cluster call |
|---|---|---|---|---|
| 1 | news classifier ≥ 0.05117; ranker top 2 | Haiku 5.5, production prompt | — | Opus 5.5, production prompt |
| 2 | news classifier ≥ 0.05117; ranker top 2 | DeepSeek V4-Flash (DeepInfra), identity prompt | — | Sonnet 5.5, cluster-news prompt |
| 3 | ranker top 2 | DeepSeek V4-Flash (DeepInfra), identity prompt | Haiku 5.5, gate prompt | Opus 5.5, production prompt |
| 4 | news classifier ≥ 0.05117; ranker top 2; best tagger's spans for the hint | DeepSeek V4-Flash (DeepInfra), production prompt + untracked hint | — | Opus 5.5, production prompt |
| 5 | news classifier ≥ 0.05117; ranker top 2 | DeepSeek V4-Flash (DeepInfra), identity prompt | — | Opus 5.5, cluster-news prompt |

The prompts are NEU-3037's, unchanged (its doc's *Prompts* table and checksums).

## What NEU-3038 needs

The frozen models, by file under `spike-data/` and SHA-256. The classifier and the rankers
are fitted on the training weeks and the fixture, and the replays above read their
out-of-fold scores. The tagger is trained on the archive only, which neither population is in.

| Model | File | SHA-256 |
|---|---|---|
| Tagger: GLiNER news, archive-trained, "film title" at 0.5 | `ft/gliner-news-archive/pytorch_model.bin` (with its directory) | `18d4fcc5bc6587766742604482df0bbe9f9213a518002c259a98d0ad36319f82` |
| News-value classifier, cut-off 0.05117 (NEU-3037's, unchanged) | `ml/news.joblib` | `d8a28954a52a5884bcd12bb1dcedcf36b546b345581a28d155d8dfa26d5a92ce` |
| Ranker with the people features, k = 2 | `rank/people.joblib` | `be61ce9f24917c3abc160ef4895526d0e1ae3e843ee43129aea3ad2807aad43c` |
| Ranker with the people source's films, k = 3 (not shortlisted; kept for the record) | `rank/people-source.joblib` | `58ef36ce2f8529b278cf51a33ecf4ba2136f600a2ef089ff4b681c18307b8c17` |

- **People source parameters,** for the record (no shortlisted arrangement reads it):
  `python -m spike_ml people --min-score 1.5 --top 2`, on seed-grade rewound credits; the
  replay reads its films through `--people`.
- **Rewound credits on the hold-out.** `spike_export.py credits` and the replay's rewind both
  run up to the hold-out guard; NEU-3038 needs the same export over its window, then
  `python -m spike_ml apply --credits` with the saved models.
- **NEU-3037's list still stands:** hold-out rows need an export path that allows the hold-out,
  and a hold-out replay never reads or writes the reply cache.

## Spend (D-3039.12)

| Item | Spend |
|---|---|
| Archive titles, Haiku 5.5 (30,520 stories) | $1.53 |
| Pool 3 relabelled, Sonnet 5.5 (78 stories, then 12 again on seed-grade credits) | $0.55 |
| Events regrouped for the finds | $0.01 |
| Replays: `today`, the five shortlisted and the people source's, on the leaky credits | $4.00 |
| The six ranker-reading replays again, on seed-grade credits | $0.72 |
| **This ticket** | **$6.81 of $20** |
| NEU-3036 and NEU-3037 | $44.00 |
| **The spike** | **$50.81 of $120** |

Replay spend is what each run paid (`summary.json` → `cost_usd`); the reply cache answered the
rest from NEU-3037's runs where model, instructions, day, candidate set and credits matched.

## Commands

Every command run for the figures above, from the repo root. `spike_ml` runs from `ml/` on the
host's venv for the GPU (`cd ml && PYTHONPATH=src ../spike-data/ml-host-venv/bin/python -m
spike_ml …`, paths `../spike-data/…`), or in the container as `task ml:run -- …` (paths
`/work/spike-data/…`); the harness scripts run in the backend container
(`docker compose exec -T upmovies-backend python scripts/…`). Names in `<>` are filled per row.

```sh
# Exports and labels
scripts/spike_export.py credits --from 2026-11-09 --to 2026-12-07 --out spike-data/credits.jsonl
scripts/spike_export.py archive --before 2026-11-09 --out spike-data/archive.jsonl
scripts/spike_label.py titles --every --rows spike-data/archive.jsonl --out spike-data/archive.titles-haiku.jsonl

# Fine-tunes (host GPU)
spike_ml finetune --tagger <t> --history history.jsonl --out-dir ft --device mps --name <t>-ft
spike_ml finetune --tagger gliner-multi --history history.jsonl --swap --catalog credits.jsonl \
  --fixture fixture.jsonl --labels training.labels.3039.jsonl --out-dir ft --device mps --name gliner-multi-swap
spike_ml finetune --tagger <t> --archive archive.jsonl --archive-spans archive.titles-haiku.jsonl \
  --out-dir ft --device mps --name <t>-archive

# Title recall (host GPU tags; recall anywhere)
spike_ml tag --tagger <t> [--model ft/<name>] --device mps --rows <pop>.tagset.jsonl --out tags/<pop>.<name>.jsonl
spike_ml recall --rows fixture.tagset.jsonl --tagged tags/fixture.<name>.jsonl …
spike_ml recall --rows training.tagset.jsonl --labels training.labels.jsonl --tagged tags/training.<name>.jsonl …
spike_ml recall --rows fixture.tagset.jsonl --ceiling            # and the training tagset, with --labels

# CPU time and memory (container, one at a time, app containers stopped)
task ml:run -- tag --tagger <t> [--model /work/spike-data/ft/<name>] --device cpu \
  --rows /work/spike-data/training.tagset.jsonl --out /work/spike-data/tags/cpu.<name>.jsonl

# The best tagger over every story; the people source; the rankers
spike_ml tag --tagger gliner-news --model ft/gliner-news-archive --device mps --rows <pop>.jsonl --out <pop>.tags-best.jsonl
spike_ml people --rows <pop>.jsonl --credits credits.jsonl --min-score 1.5 --top 2 --out people/<pop>.jsonl
spike_ml rank --fixture fixture.jsonl --training training.jsonl --labels training.labels.3039.jsonl \
  --spans-fixture fixture.tags-best.jsonl --spans-training training.tags-best.jsonl \
  --credits credits.jsonl [--people [--people-source people/source.jsonl]] --out-dir rank --name <base|people|people-source>

# Pool 3's relabel, the steps, the identity decider, the pools
spike_ml augment --rows training.jsonl --labels training.labels.jsonl --people people/training.jsonl \
  --credits credits.jsonl --out people/pool3.rows.new.jsonl
scripts/spike_label.py label --rows spike-data/people/pool3.rows.todo.jsonl --out spike-data/people/pool3.labels.todo.jsonl --cap 1
scripts/spike_score.py steps --rows spike-data/training.jsonl --labels spike-data/training.labels.3039.jsonl \
  --spans spike-data/training.tags-best.jsonl --news-scores spike-data/ml/news.scores.jsonl --news-cutoff 0.05117 \
  --ranks spike-data/rank/people.ranks.jsonl --ranker-k 2
scripts/spike_score.py identity --fixture spike-data/fixture.jsonl --rows spike-data/training.jsonl \
  --labels spike-data/training.labels.3039.jsonl --ranks spike-data/rank/people.ranks.jsonl \
  --news-scores spike-data/ml/news.scores.jsonl --news-cutoff 0.05117
scripts/spike_score.py pools --fixture spike-data/fixture.jsonl --rows spike-data/training.jsonl \
  --labels spike-data/training.labels.jsonl --people spike-data/people/fixture.jsonl spike-data/people/training.jsonl \
  --no-title spike-data/training.no-title.jsonl --relabels spike-data/people/pool3.labels.seed.jsonl

# Replays and their scores (identity>cluster-news-people reads rank/people-source.ranks.jsonl
# and --people spike-data/people/source.jsonl)
scripts/replay_arrangement.py --arrangement <arr> --from 2026-11-30 --to 2026-12-07 --out replays/3039/<arr> \
  --spans spike-data/training.tags-best.jsonl --news-scores spike-data/ml/news.scores.jsonl \
  --ranks spike-data/rank/people.ranks.jsonl
scripts/spike_score.py replay --run replays/3039/<arr> --baseline replays/3039/today --rows spike-data/training.jsonl \
  --labels spike-data/training.labels.3039.jsonl --events spike-data/training.events.3039.jsonl
```

`<arr>` on disk has `>` written as `_`. `people/source.jsonl` is the fixture's and the training
weeks' people-source outputs concatenated.

## Approximations

- **Model labels,** as in NEU-3037: every training-week figure is scored against Sonnet 5.5,
  and Claude arrangements may be favoured.
- **The rewind** (D-3039.1): a removed credit returns with no character and at the end of the
  billing order; a film's collection is not rewound; a credit added before 2026-08-12 has no
  history and counts as always present. Only seed-grade credits are read at all (§ *The
  rewind*): D-3039.6's producer and composer features, and cast below 5th, could not be
  measured without leaking future credits, so they were not.
- **The title-swap catalog** was the first, leaky credits export. The swap draws only titles,
  which the leak does not touch.
- **NEU-3037's `training.jsonl` is not rewound.** Its candidate rows still show today's cast;
  the rewound credits are the side file `credits.jsonl`, which the ranker and the people source
  read in its place (the spec's preferred side file).
- **Title recall on the training weeks reads NEU-3037's labels,** not the revised ones: the
  tagset is NEU-3037's 399 should-publish stories, drawn before the six finds.
- **Recall was tagged on MPS, timing on CPU.** The host's GPU produced the spans the recall
  columns score; the container's CPU produced the timing columns. The CPU runs' spans are not
  scored.
- **`ml/uv.lock` moved under the taggers.** Locking Flair 0.15.1 resolved transformers to 4.57.6
  and huggingface-hub to 0.36.2. GLiNER medium's fixture recall reproduces NEU-3037's 0.781
  under the new lock.
- **Two history-only fine-tunes exited with status 1 and no traceback** partway through
  training (NuNER at step 366, GLiNER large at 415 of 678), after an earlier run of three GPU
  jobs beside Docker had crashed the Mac. The cause was not found. Each was re-run once, alone,
  under Python's fault handler, and finished; their rows are the re-runs.
- **The doubtful find** above counts toward the people source's bar; without it the source
  still qualifies, at 5.
- **Pool 3's relabel is partial.** Only the 12 stories whose added films changed under the
  seed-grade credits were asked again; the other 68 keep the labels Sonnet gave them with the
  first export's films.
- **One exploration week,** as in NEU-3037.
