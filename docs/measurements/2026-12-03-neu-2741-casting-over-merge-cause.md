# Why later signings attach to an earlier casting event — 2026-12-03

> NEU-2741, the investigation NEU-1091 asked for
> (`2026-12-02-neu-1091-post-expansion-remeasurement.md` → *Over-merged casting events*). It reads
> the 27 casting events that note marks "over-merge: a later casting announcement", all of them
> and not a sample, on the same prod-refreshed local database (last run **2026-11-13 23:00 UTC**,
> stories from 2026-08-15 to 2026-11-13).
> Every count is printed by `2026-12-03-neu-2741-queries.sql`. The decisions read by hand, with
> the verdict given to each, are the 95 rows of `2026-12-03-neu-2741-decisions.csv`, in three
> sets: `over-merge` (the 39 calls below), `new-event` and `continuation` (the two comparison
> sets). Its `shown_events` column holds what each call was shown of the film's existing events,
> and `placed_headlines` the stories it placed. Their summaries are printed by sections B and E
> of the query file.
> The model was not re-run. Each verdict says what a call was shown and what it did, not what it
> would do again.

## Outcome

The 27 events took in 44 later stories through **39 cluster calls**. Two of those calls attached
follow-up coverage and not a signing. The other **37 attached a later signing**, and they sort
like this:

| Cause | Calls | Events where every later signing has this cause |
|---|---|---|
| The prompt rule followed as written | **28** | 18 |
| The model disregarding the rule | **9** | 7 |
| The later performers missing from what the model saw | **0** | 0 |

Two events, *Lizard Music* and *PREPPY*, have one call of each of the first two kinds.

**The cause is the prompt's casting rule, and the sort above understates how.** The rule tells
the model to attach a story that names a performer already in a casting event, and also to open a
new event for a different performer. A story about a later signing nearly always does both, and
the model then goes either way. Over the same window it formed a new casting event 32 times
beside an existing one, 29 of them for a later signing, and in 20 of those the story named an
earlier performer in the same way as the 28. See
[The rule does not decide the outcome](#the-rule-does-not-decide-the-outcome).

**The fix chosen is to rewrite that rule**, so that the test is who a story reports as newly
joining and not who it names. It is NEU-2743. A cast comparison in the attach branch is not
chosen, for the reasons under [The fix](#the-fix).

## What was rebuilt, and from what

The ticket expected to read the model's input and reply from `ingest.llm_call`. That table holds
tokens, latency and cost, and neither the prompt nor the reply. So each call was rebuilt from the
tables `build_cluster_request` reads (`src/upmovies/link/cluster.py`), as they stood when the
call ran:

- **A call** is one film in one daily link run. Its new stories are the film's stories linked
  that day.
- **The existing events** are the film's most recent 25 created before the call, each with its
  type, its confidence and the headlines of its three most recent stories.
- **A new story** is its title and the first 500 characters of its feed summary.

The decision is read from the outcome. A story-sourced casting event gains a story after the run
that formed it only when the model answers with that event's number. The code's own attaches
(`dedup_attach`, `catalog_attach`) never target one. All 44 later stories reached their event in
a later run than the one that formed it, so all 39 calls are the model choosing to attach.

Four things the tables cannot give back: stories the same call rejected, stories it held for a
later run, the order the new stories were numbered in, and `occurred_at` as it stood that day.
None changes which headlines an event showed. The reply's own `cast` list is gone for good. Where
a call's mention rows survive (`news.story_person`, from late September on) they show the model
did read the new performers: it listed them against the `casting` beat. That is 30 of the 39
calls, with 184 mention rows, 157 of them on the casting beat (query C4).

## What the model is shown of an event

This matters for every verdict below. An existing event reaches the model as four fields:

```json
{"event": 1, "type": "casting", "confidence": "confirmed",
 "headlines": ["Regina Hall Joins Jennifer Aniston In Universal’s Holiday Comedy ‘Naughty’", "…"]}
```

- **There is no cast list.** `Event.subject_key` is not in the payload. "A performer who already
  appears in an existing casting event" can only mean a name in one of at most three headlines.
- **There is no date.** Neither the event nor the new story carries one. The model cannot tell a
  second report from the same afternoon from a signing five weeks later.
- **The headlines are the three most recent.** Each over-merge changes what the event looks like
  to the next call. By 2026-10-23 the *Naughty* event showed Samara Weaving, Ike Barinholtz and
  Regina Hall. The headline for Chase Sui Wonders, whose signing formed it, was no longer shown.
- **A catalog-sourced event shows no headlines** until a trade story attaches to it. All 28
  catalog-sourced casting events these calls were shown had none. A film's "via TMDB" casting
  events reached the model as `casting` with an empty list.

## The 39 calls

Runs are 2026 dates. "Named" is a performer from the target event's shown headlines who also
appears in the new story's title or its 500 characters of summary. "Recap" means the summary
lists them as cast already announced.

| Film, run | The event's headlines named | The new story reported | Earlier cast it named | Cause |
|---|---|---|---|---|
| *Bad Influence*, 10-30 | Gomez, McGraw, Champion | John Cho, Ethan Suplee and others | all three, as a recap | followed |
| *C.L.A.Y.*, 11-04 | Cage, Sheen, Mollà, Sakraya, Topol | Brenton Thwaites, Erin Moriarty | Cage in the title; all five as a recap | followed |
| *Compassionate Release*, 11-10 | Parris, Washington | Miles Caton | Washington in the title | followed |
| *Copperhead*, 09-15 | Momoa, Huerta, Arjona, Sutherland, Teller | Shea Whigham and five more, "round out the cast" | none | disregarded |
| *Deadlocked*, 09-01 | Calle, Foxx | KiKi Layne, Luke Hemsworth | both, as a recap | followed |
| *Deadlocked*, 09-26 | Layne, Hemsworth, Calle, Foxx | Marko Zaror, Tyrik Johnson | all four, as a recap | followed |
| *Egg Baby*, 10-22 | Michelle Rodriguez | seven additions | none | disregarded |
| *Iron Jane*, 10-23 | Rex, González, Sklenar | Rafael Casal and four more, as production wraps | González, Sklenar | followed |
| *Lincoln in the Bardo*, 09-04 | Dafoe, Bailey, Dinklage, Hanks | Meryl Streep, Colman Domingo, Bill Hader | Hanks, Dafoe | followed |
| *Lizard Music*, 10-16 | Andrew Dice Clay | Domingo, Goldblum, McAdams, Krumholtz | Clay, last in a recap of seven | followed |
| *Lizard Music*, 10-31 | Domingo, Goldblum, McAdams, Krumholtz, Clay | Raye | none: the recap is cut off at 500 characters before Clay | disregarded |
| *Love Love*, 08-27 | Rudolph, McDonald, McDermott | Desmond Chiam and four more | none: the recap names the two leads, who are in no event | disregarded |
| *My Jesus*, 11-10 | Barlow, Casalegno, Bridges | Cheyenne Jackson, Carly Pearce and four more | all three, as a recap | followed |
| *Narcs*, 09-26 | Mason Thames | Ella Bright | Thames in the title | followed |
| *Narcs*, 10-14 | Bright, Thames | Farris, Minetree, Macqueen "round out the cast" | both, as a recap | followed |
| *Naughty*, 10-08 | Wonders, Aniston | Regina Hall | Aniston in the title | followed |
| *Naughty*, 10-09 | Hall, Wonders, Aniston | Ike Barinholtz | Aniston in the title; Hall, Wonders as a recap | followed |
| *Naughty*, 10-22 | Barinholtz, Hall, Wonders, Aniston | Samara Weaving | Aniston in the title | followed |
| *Naughty*, 10-23 | Weaving, Barinholtz, Hall, Aniston | Kate Berlant, John Early | Aniston | followed |
| *Old Friends New Friends*, 09-12 | Kathryn Newton | François Arnaud | Newton, and the four in the film's other casting event | followed |
| *Old Friends New Friends*, 10-02 | Hedges, Schwarzenegger, Viswanathan, Gelula | Ella Hunt, Moses Ingram "round out the cast" | none: Mike Birbiglia, shown as the director | disregarded |
| *One Night Out*, 10-17 | Hodge, Mosaku | Rory Culkin and three more | both in the title | followed |
| *Playmates*, 10-07 | Depp, Pullman, Elle | Jessica Biel, from two outlets | all three, as a recap | followed |
| *Playmates*, 10-09 | Biel, Depp | Hugh Hefner's widow asks Biel to step down, from four outlets | Biel | not a signing |
| *PREPPY*, 10-16 | Connor, Silvers | Talia Ryder, Elizabeth Marvel, Bill Camp | both | followed |
| *PREPPY*, 10-24 | Ryder, Marvel, Camp, Connor, Silvers | Megan Lawless, Lili Taylor and six more | none | disregarded |
| *Pumping Black*, 10-15 | Gage, Akpobome, Bailey, Portman | Quinn-Toye, Tønnesen, Worthalter, Hale | Bailey, Portman in the title | followed |
| *Scapegoat*, 09-26 | Law, Johansson | Ella Purnell, Caleb Landry Jones, Samba Schutte | none | disregarded |
| *Seasons*, 08-21 | Reynor, James | Ron Perlman, from two outlets | James in a title; both in a summary | followed |
| *Seasons*, 08-28 | Perlman, James, Reynor | Elizabeth McGovern | all three | followed |
| *Seasons*, 09-02 | McGovern, Perlman, James | Wes Studi, Dane DiLiegro | James in the title; all three as a recap | followed |
| *Supermax*, 09-02 | Nicholas Alexander Chavez "and three others" | Melissa Leo | none: Will Smith, who is in no event | disregarded |
| *Survive: The Game*, 11-05 | Holt, Alexander, Campbell | Pappas, Berger, Greetham | all three in the title | followed |
| *The Decline of F\*cking Western Civilization*, 10-17 | Kutcher, Brie, Williams | Kal Penn and eleven more, as production wraps | none | disregarded |
| *Throttled*, 10-08 | Wallace, Heuston | Julio Peña | both, as a recap | followed |
| *Throttled*, 10-30 | Peña, Wallace, Heuston | Rome Flynn | Wallace | followed |
| *Untitled Fred Astaire Biopic*, 10-02 | Carpenter, Qualley, Holland | Talia Ryder | Holland in the title; Qualley, Carpenter | followed |
| *Upgraded 2*, 10-29 | Bibb, Mendes | the shoot is under way in Venice | both | not a signing |
| *Upgraded 2*, 11-12 | Mendes, Bibb | Marisa Tomei | both, as a recap | followed |

### The three causes

**The rule followed as written: 28 calls.** The rule's first sentence is "when a new story names
a performer who already appears in an EXISTING casting event — alone or alongside others — attach
it there". In these 28 the story does name one, so the model did what that sentence says. In 12
the name is in the title ("Regina Hall Joins Jennifer Aniston…"). In the other 16 it is only in
the summary, usually as the trade's standard recap of the cast already announced.

That is why NEU-1091 counted so few. It matched recorded performers against headlines alone and
found them in 12 of the 44 stories. The model also reads the summary.

**The model disregarding the rule: 9 calls.** Nothing the model was shown names a performer from
the event's headlines, so the first sentence does not apply and the last one does: "open a new
casting event only for a genuinely different performer or role". The model attached anyway. Two
things about the nine:

- Seven present the news as additions to a cast: "rounds out the cast", "adds seven". The rule's
  middle sentence calls "a fuller cast list" a continuation, and these read like one.
- In four the summary names other cast, but nobody the event's headlines show: a lead cast before
  the film was tracked, the director, or a recap cut off at 500 characters.
- One of the nine is a close call. *Old Friends New Friends* on 10-02 names Mike Birbiglia, who is
  in both of the target event's headlines as the director and whom the summary calls "also part
  of the cast". Read as a performer shown, that call is "followed", and so is the film's 09-11
  call in the comparison below. The counts become 29 and 8, and the comparison is unchanged
  (58% and 50%).

**The later performers missing: none.** In all 37 calls the performers newly joining are named in
the title or in the 500 characters. The cut never removed the news itself.

**The two calls that are not signings.** *Playmates* on 10-09 and *Upgraded 2* on 10-29 attached
coverage that follows from a signing already in the event. The rule sends them there too. They
are in NEU-1091's count of 44 later-day stories (5 of them) and they are not later signings.

## The rule does not decide the outcome

If the rule's first sentence caused the attach, the model should split when a story names nobody
already shown, and attach when it does. It does neither reliably.

Over the same window the model **formed a new casting event 32 times** on a film that already had
a story-sourced casting event. These are the decisions NEU-1091 counted as correct splits, taken
here per event formed. Three of the 32 were formed for an interview and not a signing. The other
**29 were formed for a later signing**, which makes them the like-for-like comparison for the 37.
Read the same way:

| The new story… | Attached (the 37 over-merges) | Formed a new event (the 29) | Attached |
|---|---|---|---|
| names a performer shown in an existing casting event | 28 | 20 | 58% |
| names none | 9 | 9 | 50% |

The recap that explains 28 over-merges is also present in 20 correct splits. *Miami Vice '85*
formed five new events for stories that each named Michael B. Jordan and Austin Butler, both
shown. *Naughty* attached four such stories and then, on 10-30, formed a new event for a fifth.

What separates the two columns better is what the film's events already looked like:

| Story-sourced casting events the call was shown | Attached | Formed a new event | Attached |
|---|---|---|---|
| one | 32 | 13 | 71% |
| two or more | 5 | 16 | 24% |

Query C1 prints 34 and 5 against 14 and 18. Those are every call of the two sets. The table
leaves out the two attaches that are not signings and the three interviews.

With one casting event shown the model mostly kept adding to it. With two or more it mostly
formed another. *Snoop* accounts for 9 of the 29 and *Miami Vice '85* for 5, so the second table
leans on two films and is a pattern, not a rate.

Neither table holds the five later signings *Miami Vice '85* attached to its first casting event
(08-18, 08-21, 08-28, 09-29 and 10-01). That event was formed before the window, so it is not one
of the 27. All five stories name Jordan and Butler, and two of the calls were shown two story
casting events, between the film's new events of 09-18 and 10-02. Counted in, the direction holds
and the second table narrows: 33 attached against 20 for stories naming a shown performer (62%),
35 against 13 with one event shown (73%), and 7 against 16 with two or more (30%).

So the accurate statement of the cause is this. **For a later signing whose story names the
earlier cast, the rule's first and last sentences give opposite answers, and the model picks one
without a stable reason.** Every one of these decisions followed one sentence and disregarded the
other. The 28 are the times it followed the first.

## Why the rule is written that way

The rule came from NEU-483 on 2026-07-03, against the opposite defect: one signing logged twice
(Monica Barbaro, two days apart) and four times (Chase Yi and Sonia Mena, over three days). Its
spec chose a prompt instruction "rather than building a deterministic entity-matching guardrail".

That guardrail was built the next day (NEU-492) and has grown since. The create branch of
`apply_cluster_decisions` works out which names in the group's `cast` are new to the film. If
none is, it drops the story as `casting-recorded` and forms no event. So a repeat report of a signing
no longer forms a second card when the model calls it a new group, provided the group's `cast`
holds only names already recorded. The model's `cast` also carries co-stars named as context, and
one unrecorded name among them still forms a card. (A group whose names match a catalog-sourced
casting event attaches to that one instead, as `catalog_attach`.) The breadth of the rule's first
sentence is left over from before that check.

What the rule still does that code does not is keep follow-up coverage on its card. 24 calls
attached a later story to one of the 62 casting events NEU-1091 read as one beat. All 24 are
reactions, interviews, market reports or a second outlet's report of the same announcement. **None
reports a performer joining whom the event did not already have.** Two come near it. *Better Than
the Movies* on 09-30 names the film's leads, David Iacono and Beatrice Kitsos, in passing. One for
*Tangled* reports a second casting without naming who. The fuller cast list that the rule's middle sentence protects did not arrive
in a later run once in this window. *The Bell Jar*, the split beat NEU-1091 found, was two groups
formed by one call and not a failed attach.

## The fix

**Chosen: rewrite the prompt's casting rule (NEU-2743).** A casting beat is a signing. A story
attaches to an existing casting event only when it reports that same signing again. A story
reporting a performer joining who is not in that event forms a new one, even when it names the
cast already announced. Why this and not something else:

- **It removes the contradiction that the data shows.** The performers newly joining are in front
  of the model in 37 of 37 calls, and 20 times it formed a new event for a story that named the
  earlier cast in the same way. The instruction is what points it the wrong way. Who is already
  in an event the model still has to judge from at most three headlines, which is what the
  payload changes at the end of this section are for.
- **The create branch already does the cast comparison.** A story the reworded rule sends there
  gets a card when it names a new performer and is dropped as `casting-recorded` when it does
  not. A repeat report of a signing is still caught there, within the limit given under
  [Why the rule is written that way](#why-the-rule-is-written-that-way): a co-star in the
  group's `cast` whom the film has not recorded forms a card.
- **It keeps what the rule is for.** None of the 24 continuation calls reports a new performer,
  so a test of "who is newly joining" still attaches all of them.

The risk is the mirror of today's defect. Follow-up coverage that the model now calls a new group
names no new performer, so the create branch drops it instead of attaching it. The create branch
dropped eight stories as `casting-recorded` in the window. They were not read, so how many were
follow-up coverage is not known. NEU-2743 therefore replays the 95 decisions read here (37 +
2, 32 and 24, made by 92 distinct calls) under the old and the new wording before the wording
ships. Section E of the query file prints each one as the JSON payload the model was sent.

**Not chosen: a cast comparison in the attach branch.**

- **It cannot be specified from what is stored.** It would compare the group's `cast` with the
  names the film has recorded. No reply is stored, so it is not known whether the model returns
  `cast` when it attaches, and its `cast` on a new event holds co-stars named only as context: the
  first *Naughty* event recorded Jennifer Aniston and Peter Dinklage from a story about Chase Sui
  Wonders joining them. A replay would have to measure both first, and the same replay tests the
  prompt.
- **It would leave the cause in place**, with the prompt still telling the model to attach and
  the code then overruling it.
- **It is the fallback.** If the reworded rule does not clear NEU-2743's thresholds, the check is
  the next thing to design. It would differ from the "deterministic attach rules" ADR-0004
  rejected in one respect: those rules would have decided attaches in the model's place, and this
  would only send a model's attach to the create branch, where the existing cast comparison and
  catalog lookup decide. That is still a narrowing of ADR-0004 and would need to say so.

Two changes to the payload would also help and are not part of the fix: each casting event's
recorded performers, and dates. They are worth trying only if wording alone does not hold.

## What this note does not cover

- **The model was not re-run.** "Followed" and "disregarded" describe what a call was shown and
  what it did. NEU-2743's replay is the test.
- **The count of 27 is a floor.** It holds events formed in the window. Three casting events
  formed before it took in 9 more stories during it and were given no verdict. Seven of the nine
  went to *Miami Vice '85*'s first casting event, for five later signings. Those five calls were
  read only for the paragraph that follows the two comparison tables.
- **The verdicts were given by one reader**, from the title and summary the model saw, and the
  `names_shown_performer` column is a judgement about names in headlines, not a query.
- **The baseline's 4 over-merged events were not rebuilt.**
- **Over-merges in other event types** remain uncounted, as NEU-1091 left them.
- **The cluster-decision log lines** (NEU-970) were not read. For these events the outcome
  already says what the model asked for.
