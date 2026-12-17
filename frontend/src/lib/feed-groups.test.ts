import { describe, expect, it } from "vitest";
import {
  MAX_DAY_POSTERS,
  UPDATE_GROUPS,
  dayPosterLeads,
  filmsInReadingOrder,
  groupByDay,
  groupByEntity,
  groupByFollowBlock,
  groupByUpdateGroup,
  groupCardsByUpdateGroup,
  groupEventsByDay,
  layoutFeedDay,
  layoutTimelineDay,
  rowKey,
  showsBeat,
  showsConfidence,
  updateGroupOf,
} from "@/lib/feed-groups";
import type { FeedDayItem, FeedVia, FilmEvent } from "@/api/types";

function item(day: string, film_ref: string, overrides: Partial<FeedDayItem> = {}): FeedDayItem {
  return {
    film_ref,
    film_title: film_ref.toUpperCase(),
    release_year: 2026,
    poster_path: null,
    arc_stage: "shooting",
    production_countries: [],
    directors: [],
    day,
    top_event_type: "casting",
    event_types: ["casting"],
    event_count: 1,
    news_backed: false,
    events: [],
    ...overrides,
  };
}

describe("groupByDay", () => {
  it("returns an empty array for no items", () => {
    expect(groupByDay([])).toEqual([]);
  });

  it("buckets same-day items into one group, preserving input order", () => {
    const groups = groupByDay([item("2026-06-23", "a"), item("2026-06-23", "b")]);
    expect(groups).toHaveLength(1);
    expect(groups[0].dayKey).toBe("2026-06-23");
    expect(groups[0].items.map((i) => i.film_ref)).toEqual(["a", "b"]);
  });

  it("opens a new group on a day boundary, keeping groups newest-first", () => {
    const groups = groupByDay([
      item("2026-06-23", "a"),
      item("2026-06-23", "b"),
      item("2026-06-22", "c"),
    ]);
    expect(groups.map((g) => g.dayKey)).toEqual(["2026-06-23", "2026-06-22"]);
    expect(groups[0].items).toHaveLength(2);
    expect(groups[1].items.map((i) => i.film_ref)).toEqual(["c"]);
    expect(groups[1].heading).toContain("June 22, 2026");
  });
});

function event(created_at: string, summary: string): FilmEvent {
  return {
    event_id: "evt-default",
    event_type: "casting",
    confidence: "confirmed",
    created_at,
    occurred_at: created_at,
    summary,
    summary_edited: false,
    status: "published",
    superseded_by: null,
    video_key: null,
    provenance: "story",
    sources: [],
  };
}

describe("groupEventsByDay", () => {
  it("returns an empty array for no events", () => {
    expect(groupEventsByDay([])).toEqual([]);
  });

  it("orders days newest-first and events newest-first within a day", () => {
    // Input is ascending by created_at, as the backend returns it.
    const groups = groupEventsByDay([
      event("2026-06-22T08:00:00Z", "older day"),
      event("2026-06-23T08:00:00Z", "same day, earlier"),
      event("2026-06-23T20:00:00Z", "same day, later"),
    ]);
    expect(groups.map((g) => g.dayKey)).toEqual(["2026-06-23", "2026-06-22"]);
    expect(groups[0].events.map((e) => e.summary)).toEqual([
      "same day, later",
      "same day, earlier",
    ]);
    expect(groups[1].events.map((e) => e.summary)).toEqual(["older day"]);
  });

  it("derives the UTC day key and human heading from created_at", () => {
    const groups = groupEventsByDay([event("2026-06-23T23:30:00Z", "late evening UTC")]);
    expect(groups[0].dayKey).toBe("2026-06-23");
    expect(groups[0].heading).toContain("June 23, 2026");
  });
});

describe("groupByUpdateGroup", () => {
  function typed(event_id: string, event_type: string, overrides: Partial<FilmEvent> = {}) {
    return { ...event("2026-06-23T10:00:00Z", event_id), event_id, event_type, ...overrides };
  }

  function row(film_ref: string, ...events: FilmEvent[]): FeedDayItem {
    const types = [...new Set(events.map((e) => e.event_type))];
    return item("2026-06-23", film_ref, { events, event_types: types, top_event_type: types[0] });
  }

  /** `[heading, [film, [event ids]]]` — the shape a reader sees, without the payloads. */
  function outline(items: FeedDayItem[]) {
    return groupByUpdateGroup(items).map((group) => [
      group.label,
      group.rows.map((r) => [r.item.film_ref, r.events.map((e) => e.event_id)]),
    ]);
  }

  it("pins the group order as a literal (D-1)", () => {
    expect(UPDATE_GROUPS).toEqual(["news", "film", "cast_crew", "studio_franchise", "other"]);
  });

  it("puts each known type in its group, as D-1's table says", () => {
    // A literal copy of the table, as the digest's `test_digest_ranking.py` holds one (UX-3).
    const table: Record<string, string> = {
      now_available: "film",
      trailer: "film",
      release_date: "film",
      production_start: "film",
      production_wrap: "film",
      canceled: "film",
      casting: "cast_crew",
      cast_removed: "cast_crew",
      crew_attached: "cast_crew",
      crew_removed: "cast_crew",
      company_attached: "studio_franchise",
      company_removed: "studio_franchise",
      collection_attached: "studio_franchise",
      collection_removed: "studio_franchise",
    };
    for (const [eventType, group] of Object.entries(table)) {
      expect(updateGroupOf(eventType)).toBe(group);
    }
  });

  it("files every mapped event_type in its group, groups in the fixed order", () => {
    const types = [
      "collection_removed",
      "company_attached",
      "crew_removed",
      "casting",
      "canceled",
      "production_wrap",
      "release_date",
      "now_available",
    ];
    const items = types.map((t) => row(t, typed(t, t)));
    expect(outline(items)).toEqual([
      [
        "Film updates",
        [
          ["canceled", ["canceled"]],
          ["production_wrap", ["production_wrap"]],
          ["release_date", ["release_date"]],
          ["now_available", ["now_available"]],
        ],
      ],
      [
        "Cast and crew changes",
        [
          ["crew_removed", ["crew_removed"]],
          ["casting", ["casting"]],
        ],
      ],
      [
        "Studio and franchise changes",
        [
          ["collection_removed", ["collection_removed"]],
          ["company_attached", ["company_attached"]],
        ],
      ],
    ]);
  });

  it("files any unmapped type under a trailing Other updates", () => {
    // `credit_removed` would land here from a pre-split backend, and the story-only
    // `announced` / `first_look` would if they ever reached a catalog row.
    const items = [
      row("old", typed("e1", "credit_removed")),
      row("story", typed("e2", "first_look")),
      row("cast", typed("e3", "casting")),
      // Not a key a plain-object lookup would miss: an inherited property must not map.
      row("proto", typed("e4", "constructor")),
    ];
    expect(outline(items)).toEqual([
      ["Cast and crew changes", [["cast", ["e3"]]]],
      [
        "Other updates",
        [
          ["old", ["e1"]],
          ["story", ["e2"]],
          ["proto", ["e4"]],
        ],
      ],
    ]);
  });

  it("puts a reported row whole in In the news, first, whatever its types", () => {
    const source = { url: "https://x.test/1", source: "X", title: "One", published_at: null };
    const reported = {
      ...row("reported", typed("e1", "trailer", { sources: [source] }), typed("e2", "casting")),
      news_backed: true,
    };
    const groups = groupByUpdateGroup([row("tmdb", typed("t1", "trailer")), reported]);
    expect(groups.map((g) => [g.key, g.note, g.rows.map((r) => r.item.film_ref)])).toEqual([
      ["news", null, ["reported"]],
      ["film", "From TMDB", ["tmdb"]],
    ]);
    expect(groups[0].rows[0].events.map((e) => e.event_id)).toEqual(["e1", "e2"]);
    expect(groups[0].rows[0].events[0].sources).toEqual([source]);
  });

  it("gives a film with a date change and a wrap one row, and a casting a second group", () => {
    // Acceptance 3: one row per film per group, each holding all its lines for that group.
    const heat = row(
      "heat",
      typed("date", "release_date"),
      typed("cast", "casting"),
      typed("wrap", "production_wrap"),
    );
    expect(outline([heat])).toEqual([
      ["Film updates", [["heat", ["date", "wrap"]]]],
      ["Cast and crew changes", [["heat", ["cast"]]]],
    ]);
    // The row carries the whole item, so it can render the film's full header.
    expect(groupByUpdateGroup([heat])[0].rows[0].item).toBe(heat);
  });

  it("keeps the backend's film order in a group, titles out of alphabetical order", () => {
    // NEU-3069: the backend sends film order (most popular first); grouping only partitions.
    const items = [
      { ...row("z-film", typed("z1", "casting")), film_title: "Z Film" },
      { ...row("b-film", typed("b1", "release_date"), typed("b2", "casting")), news_backed: true },
      { ...row("a-film", typed("a2", "casting"), typed("a1", "casting")), film_title: "Alpha" },
    ];
    expect(outline(items)).toEqual([
      ["In the news", [["b-film", ["b1", "b2"]]]],
      [
        "Cast and crew changes",
        [
          ["z-film", ["z1"]],
          ["a-film", ["a2", "a1"]],
        ],
      ],
    ]);
  });

  it("files a no-events fallback row under each group its event_types fall in", () => {
    const fallback = item("2026-06-23", "old-backend", {
      events: [],
      event_types: ["casting", "cast_removed", "trailer"],
    });
    expect(outline([fallback])).toEqual([
      ["Film updates", [["old-backend", []]]],
      ["Cast and crew changes", [["old-backend", []]]],
    ]);
  });

  it("returns no groups for no items", () => {
    expect(groupByUpdateGroup([])).toEqual([]);
  });
});

describe("groupCardsByUpdateGroup", () => {
  const card = (event_id: string, event_type: string) => ({ event_id, event_type });

  it("puts the news cards first, then each other card in its type's group, in arrival order", () => {
    const groups = groupCardsByUpdateGroup(
      [card("n1", "casting")],
      [
        card("c1", "casting"),
        card("d1", "release_date"),
        card("x1", "first_look"),
        card("c2", "crew_removed"),
      ],
    );
    expect(groups.map((g) => [g.key, g.label, g.events.map((e) => e.event_id)])).toEqual([
      ["news", "In the news", ["n1"]],
      ["film", "Film updates", ["d1"]],
      ["cast_crew", "Cast and crew changes", ["c1", "c2"]],
      ["other", "Other updates", ["x1"]],
    ]);
  });

  it("leaves out empty groups", () => {
    expect(groupCardsByUpdateGroup([], [])).toEqual([]);
    expect(groupCardsByUpdateGroup([], [card("s", "company_attached")]).map((g) => g.key)).toEqual([
      "studio_franchise",
    ]);
  });
});

describe("showsBeat and showsConfidence (D-6)", () => {
  it("keep the beat pill under In the news and Other updates only", () => {
    expect(UPDATE_GROUPS.filter(showsBeat)).toEqual(["news", "other"]);
  });

  it("keep the unconfirmed badge under In the news only", () => {
    expect(UPDATE_GROUPS.filter(showsConfidence)).toEqual(["news"]);
  });
});

function via(
  entity_type: FeedVia["entity_type"],
  entity_id: string,
  name: string | null = `${entity_type} ${entity_id}`,
): FeedVia {
  return { entity_type, entity_id, name, ref: name === null ? null : `${entity_id}-slug` };
}

function typedEvent(event_id: string, event_type = "casting"): FilmEvent {
  return { ...event("2026-06-23T10:00:00Z", event_id), event_id, event_type };
}

/** A timeline row for `film_ref` reached through `reach` (null: a title row). */
function reached(
  film_ref: string,
  reach: FeedVia | null,
  events: FilmEvent[] = [typedEvent(`${film_ref}-e`)],
  overrides: Partial<FeedDayItem> = {},
): FeedDayItem {
  const types = [...new Set(events.map((e) => e.event_type))];
  return item("2026-06-23", film_ref, {
    via: reach,
    events,
    event_types: types,
    top_event_type: types[0],
    ...overrides,
  });
}

describe("groupByFollowBlock", () => {
  function outline(items: FeedDayItem[]) {
    return groupByFollowBlock(items).map((block) => [
      block.key,
      block.label,
      block.items.map((i) => i.film_ref),
    ]);
  }

  it("lays the blocks out Films, People, Studios, Franchises whatever order the rows arrive in", () => {
    const items = [
      reached("f1", via("franchise", "10")),
      reached("s1", via("company", "20")),
      reached("p1", via("person", "30")),
      reached("t1", null),
    ];
    expect(outline(items)).toEqual([
      ["films", "Films", ["t1"]],
      ["people", "People", ["p1"]],
      ["studios", "Studios", ["s1"]],
      ["franchises", "Franchises", ["f1"]],
    ]);
  });

  it("omits a block with no rows", () => {
    const items = [reached("p1", via("person", "30")), reached("f1", via("franchise", "10"))];
    expect(outline(items)).toEqual([
      ["people", "People", ["p1"]],
      ["franchises", "Franchises", ["f1"]],
    ]);
  });

  it("files a row without a via field — an older backend — under Films (FB-9)", () => {
    // `item` builds a row with no `via` key at all, as a pre-FB-12 backend ships it.
    const legacy = item("2026-06-23", "legacy");
    expect("via" in legacy).toBe(false);
    expect(outline([legacy, reached("titled", null)])).toEqual([
      ["films", "Films", ["legacy", "titled"]],
    ]);
  });

  it("keeps the input order within a block", () => {
    const items = [
      reached("b", via("person", "1")),
      reached("a", via("person", "2")),
      reached("c", via("person", "1")),
    ];
    expect(outline(items)).toEqual([["people", "People", ["b", "a", "c"]]]);
  });

  it("returns no blocks for no items", () => {
    expect(groupByFollowBlock([])).toEqual([]);
  });
});

describe("groupByEntity", () => {
  /** `[entity key, [[film, event id]]]` — what a reader sees, without the payloads. */
  function outline(items: FeedDayItem[]) {
    return groupByEntity(items).map((row) => [
      row.key,
      row.lines.map((line) => [line.item.film_ref, line.event.event_id]),
    ]);
  }

  it("merges one entity's rows across films into one row, its lines tagged by film", () => {
    const villeneuve = via("person", "137427", "Denis Villeneuve");
    const dune = reached("dune", villeneuve, [typedEvent("d1"), typedEvent("d2", "crew_attached")]);
    const rama = reached("rama", villeneuve, [typedEvent("r1", "crew_attached")]);
    const rows = groupByEntity([dune, rama]);
    expect(rows).toHaveLength(1);
    expect(rows[0].via).toEqual(villeneuve);
    expect(outline([dune, rama])).toEqual([
      [
        "person:137427",
        [
          ["dune", "d1"],
          ["dune", "d2"],
          ["rama", "r1"],
        ],
      ],
    ]);
    // A line carries its whole row, so it can render the film's title and parenthetical.
    expect(rows[0].lines[2].item).toBe(rama);
  });

  it("orders lines by the film's natural title, then the backend's event order", () => {
    const pugh = via("person", "1373737", "Florence Pugh");
    const items = [
      reached("zebra", pugh, [typedEvent("z1")], { film_title: "Zebra" }),
      reached("the-banana", pugh, [typedEvent("b2"), typedEvent("b1")], {
        film_title: "The Banana",
      }),
      reached("apple", pugh, [typedEvent("a1")], { film_title: "apple" }),
    ];
    expect(outline(items)).toEqual([
      [
        "person:1373737",
        [
          ["apple", "a1"],
          ["the-banana", "b2"],
          ["the-banana", "b1"],
          ["zebra", "z1"],
        ],
      ],
    ]);
  });

  it("sorts people by name as written, casefolded, with no article stripping", () => {
    const items = [
      reached("x", via("person", "1", "The Rock")),
      reached("x", via("person", "2", "zendaya")),
      reached("x", via("person", "3", "Anya Taylor-Joy")),
      reached("x", via("person", "4", "billie piper")),
    ];
    // "The Rock" sorts under T, not R.
    expect(groupByEntity(items).map((row) => row.via.name)).toEqual([
      "Anya Taylor-Joy",
      "billie piper",
      "The Rock",
      "zendaya",
    ]);
  });

  it("sorts studios and franchises by the natural title sort", () => {
    const items = [
      reached("x", via("company", "1", "Legendary Pictures")),
      reached("x", via("company", "2", "The Apple Studio")),
      reached("x", via("company", "3", "a24")),
    ];
    expect(groupByEntity(items).map((row) => row.via.name)).toEqual([
      "a24",
      "The Apple Studio",
      "Legendary Pictures",
    ]);
    const franchises = [
      reached("x", via("franchise", "1", "The Matrix Collection")),
      reached("x", via("franchise", "2", "Dune Collection")),
    ];
    expect(groupByEntity(franchises).map((row) => row.via.name)).toEqual([
      "Dune Collection",
      "The Matrix Collection",
    ]);
  });

  it("breaks a tie on name by entity_id", () => {
    const items = [
      reached("x", via("person", "2", "Chris Evans")),
      reached("y", via("person", "1", "chris evans")),
    ];
    expect(groupByEntity(items).map((row) => row.key)).toEqual(["person:1", "person:2"]);
  });

  it("puts an entity the catalog cannot name after every named one (FB-10)", () => {
    const items = [
      reached("x", via("person", "1", null)),
      reached("y", via("person", "2", "Zendaya")),
    ];
    expect(groupByEntity(items).map((row) => row.key)).toEqual(["person:2", "person:1"]);
  });

  it("keeps two entity types that share an id apart", () => {
    const items = [reached("a", via("person", "7")), reached("b", via("company", "7"))];
    expect(outline(items).map(([key]) => key)).toEqual(["company:7", "person:7"]);
  });

  it("skips title rows, and an entity left with no lines", () => {
    const noEvents = reached("fallback", via("person", "1"), [], { event_types: ["casting"] });
    expect(groupByEntity([reached("t", null), item("2026-06-23", "legacy"), noEvents])).toEqual([]);
  });

  it("groups one update group's rows, each entity holding only that group's lines", () => {
    // An entity block: update group first, then entity rows in it (D-4).
    const ramsay = via("person", "5602", "Lynne Ramsay");
    const items = [
      reached(
        "b-film",
        ramsay,
        [typedEvent("b-join", "casting"), typedEvent("b-end", "canceled")],
        {
          film_title: "Banana",
        },
      ),
      reached("a-film", ramsay, [typedEvent("a-join", "crew_attached")], { film_title: "Apple" }),
    ];
    const byGroup = groupByUpdateGroup(items).map((group) => [
      group.key,
      groupByEntity(group.rows).map((row) => [
        row.key,
        row.lines.map((line) => [line.item.film_ref, line.event.event_id]),
      ]),
    ]);
    expect(byGroup).toEqual([
      ["film", [["person:5602", [["b-film", "b-end"]]]]],
      [
        "cast_crew",
        [
          [
            "person:5602",
            [
              ["a-film", "a-join"],
              ["b-film", "b-join"],
            ],
          ],
        ],
      ],
    ]);
  });
});

describe("rowKey", () => {
  it("keys a row by its reach and film (FB-9)", () => {
    expect(rowKey(reached("dune", null))).toBe("title:dune");
    expect(rowKey(item("2026-06-23", "dune"))).toBe("title:dune");
    expect(rowKey(reached("dune", via("person", "137427")))).toBe("person:137427:dune");
    expect(rowKey(reached("dune", via("company", "923")))).toBe("company:923:dune");
  });
});

describe("layoutFeedDay", () => {
  it("lays every row out in one Films block, In the news before the other groups", () => {
    const day = layoutFeedDay([
      item("2026-06-23", "tmdb"),
      item("2026-06-23", "reported", { news_backed: true }),
    ]);
    expect(day.blocks.map((block) => [block.key, block.label])).toEqual([["films", "Films"]]);
    const [news, cast] = day.blocks[0].groups;
    expect(news).toMatchObject({ key: "news", kind: "films", label: "In the news", note: null });
    expect(news.rows.map((row) => row.item.film_ref)).toEqual(["reported"]);
    expect(cast).toMatchObject({
      key: "cast_crew",
      label: "Cast and crew changes",
      note: "Listed on TMDB, not verified",
    });
  });

  it("ignores `via`: the feed has no follows, so no row sprouts an entity block", () => {
    const day = layoutFeedDay([reached("dune", via("person", "1")), reached("rama", null)]);
    expect(day.blocks.map((block) => block.key)).toEqual(["films"]);
    expect(filmsInReadingOrder(day).map((i) => i.film_ref)).toEqual(["dune", "rama"]);
  });

  it("holds no empty group, and no block for no rows", () => {
    const day = layoutFeedDay([item("2026-06-23", "tmdb")]);
    expect(day.blocks[0].groups.map((group) => group.key)).toEqual(["cast_crew"]);
    expect(layoutFeedDay([])).toEqual({ blocks: [] });
  });

  it("folds every group but In the news to five films, when that hides three (NEU-3084)", () => {
    const films = (n: number, type: string, extra: Partial<FeedDayItem> = {}) =>
      Array.from({ length: n }, (_, i) =>
        reached(`${type}-${i}`, null, [typedEvent(`${type}-${i}-e`, type)], extra),
      );
    const day = layoutFeedDay([
      ...films(13, "trailer", { news_backed: true }),
      ...films(8, "release_date"),
      ...films(7, "casting"),
      ...films(5, "company_attached"),
    ]);
    expect(day.blocks[0].groups.map((g) => [g.key, g.rows.length, g.shown])).toEqual([
      ["news", 13, 13],
      ["film", 8, 5],
      ["cast_crew", 7, 7],
      ["studio_franchise", 5, 5],
    ]);
  });
});

describe("layoutTimelineDay", () => {
  it("lays rows out by follow block, entity blocks merged per entity", () => {
    const studio = via("company", "923");
    const day = layoutTimelineDay([
      reached("rama", studio, [typedEvent("r1", "company_attached")]),
      reached("dune", null),
      reached("arrival", studio, [typedEvent("a1", "company_attached")], { news_backed: true }),
    ]);
    expect(day.blocks.map((block) => block.key)).toEqual(["films", "studios"]);
    const [news, companies] = day.blocks[1].groups;
    expect(news).toMatchObject({ key: "news", kind: "entities" });
    expect(companies).toMatchObject({
      key: "studio_franchise",
      kind: "entities",
      label: "Studio and franchise changes",
      rows: [{ key: "company:923" }],
    });
  });

  it("puts a followed person's role and cancellation in two groups (D-4)", () => {
    const person = via("person", "1");
    const day = layoutTimelineDay([
      reached("cleopatra", person, [
        typedEvent("join", "crew_attached"),
        typedEvent("end", "canceled"),
        typedEvent("odd", "constructor"),
      ]),
    ]);
    expect(
      day.blocks[0].groups.map((group) => [
        group.label,
        group.kind === "entities" && group.rows[0].lines.map((line) => line.event.event_id),
      ]),
    ).toEqual([
      ["Film updates", ["end"]],
      ["Cast and crew changes", ["join"]],
      ["Other updates", ["odd"]],
    ]);
  });

  it("never folds: My feed holds only what the reader follows (NEU-3084 D-4)", () => {
    const day = layoutTimelineDay(Array.from({ length: 8 }, (_, i) => reached(`film-${i}`, null)));
    const [cast] = day.blocks[0].groups;
    expect(cast).toMatchObject({ kind: "films", shown: 8 });
  });

  it("leaves out an entity block whose rows carry no lines", () => {
    // A no-events fallback row has nothing for `groupByEntity` to draw.
    const day = layoutTimelineDay([reached("rama", via("person", "1"), [])]);
    expect(day).toEqual({ blocks: [] });
  });
});

describe("filmsInReadingOrder", () => {
  const refs = (items: FeedDayItem[]) => items.map((i) => i.film_ref);

  it("reads group by group, not by title", () => {
    const day = layoutFeedDay([
      reached("aardvark", null, [typedEvent("a", "casting")]),
      reached("zebra", null, [typedEvent("z", "release_date")]),
    ]);
    expect(refs(filmsInReadingOrder(day))).toEqual(["zebra", "aardvark"]);
  });

  it("lists a film once per appearance: in two groups, twice", () => {
    const day = layoutFeedDay([
      reached("heat", null, [typedEvent("h1", "release_date"), typedEvent("h2", "casting")]),
    ]);
    expect(refs(filmsInReadingOrder(day))).toEqual(["heat", "heat"]);
  });

  it("reads the Films block before a People block's In the news", () => {
    const day = layoutTimelineDay([
      reached("news", via("person", "1"), undefined, { news_backed: true }),
      reached("catalog", null),
    ]);
    expect(refs(filmsInReadingOrder(day))).toEqual(["catalog", "news"]);
  });

  it("with `folded`, lists only the rows each group shows while folded", () => {
    const day = layoutFeedDay([
      ...Array.from({ length: 8 }, (_, i) =>
        reached(`date-${i}`, null, [typedEvent(`d${i}`, "release_date")]),
      ),
      reached("cast", null, [typedEvent("c", "casting")]),
    ]);
    expect(refs(filmsInReadingOrder(day, true))).toEqual([
      "date-0",
      "date-1",
      "date-2",
      "date-3",
      "date-4",
      "cast",
    ]);
    // Without it, every rendered row, folded or not.
    expect(filmsInReadingOrder(day)).toHaveLength(9);
  });

  it("reads an entity row line by line, in film-title order", () => {
    const person = via("person", "1");
    const day = layoutTimelineDay([reached("yankee", person), reached("bravo", person)]);
    expect(refs(filmsInReadingOrder(day))).toEqual(["bravo", "yankee"]);
  });
});

describe("dayPosterLeads", () => {
  /** A title row with a poster; unlike the shared `item`, these default to *having* one. */
  function poster(film_ref: string, overrides: Partial<FeedDayItem> = {}): FeedDayItem {
    return reached(film_ref, null, undefined, { poster_path: `/${film_ref}.jpg`, ...overrides });
  }
  const leads = (day: Parameters<typeof dayPosterLeads>[0], limit?: number) =>
    dayPosterLeads(day, limit).map((i) => i.film_ref);

  it("puts each film at its first appearance in reading order", () => {
    const day = layoutTimelineDay([
      poster("news", { via: via("person", "1"), news_backed: true }),
      poster("dune"),
      poster("dune", { via: via("person", "1") }),
    ]);
    expect(leads(day)).toEqual(["dune", "news"]);
  });

  it("leads with In the news on the feed, because that group comes first", () => {
    const day = layoutFeedDay([poster("primetime"), poster("animals", { news_backed: true })]);
    expect(leads(day)).toEqual(["animals", "primetime"]);
  });

  it("skips films with no poster rather than holding a blank slot", () => {
    const day = layoutFeedDay([poster("a-no-art", { poster_path: null }), poster("b-art")]);
    expect(leads(day)).toEqual(["b-art"]);
  });

  it("caps the strip, after de-duplicating, so a backfill day does not load dozens of images", () => {
    const many = Array.from({ length: 20 }, (_, i) =>
      poster(`film-${i}`, {
        // Two groups each: every film is met twice.
        events: [typedEvent(`${i}-d`, "release_date"), typedEvent(`${i}-c`, "casting")],
        event_types: ["release_date", "casting"],
      }),
    );
    // The timeline's layout, which never folds, so only the cap stops the strip.
    expect(leads(layoutTimelineDay(many))).toHaveLength(MAX_DAY_POSTERS);
    expect(new Set(leads(layoutTimelineDay(many))).size).toBe(MAX_DAY_POSTERS);
    // In the order the API sent (NEU-3069), not "film-10" after "film-1" as a title sort had it.
    expect(leads(layoutTimelineDay(many), 3)).toEqual(["film-0", "film-1", "film-2"]);
  });

  it("skips films behind a fold and goes on to the next group (NEU-3084 D-6)", () => {
    const day = layoutFeedDay([
      ...Array.from({ length: 8 }, (_, i) =>
        poster(`date-${i}`, { events: [typedEvent(`d${i}`, "release_date")] }),
      ),
      poster("cast", { events: [typedEvent("c", "casting")] }),
    ]);
    expect(leads(day)).toEqual(["date-0", "date-1", "date-2", "date-3", "date-4", "cast"]);
  });

  it("returns nothing for a day whose films all lack posters", () => {
    expect(leads(layoutFeedDay([poster("x", { poster_path: null })]))).toEqual([]);
  });
});
