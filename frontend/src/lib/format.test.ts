import { describe, expect, it } from "vitest";
import {
  dayKey,
  filmParenthetical,
  filmParentheticalIfSent,
  formatCountryList,
  formatDayHeading,
  formatEventDate,
  formatHeadlineRelease,
  formatLanguage,
  formatRelativeDate,
  formatRuntime,
  formatUsd,
  pickRating,
  truncate,
} from "@/lib/format";
import type { HeadlineRelease, ReleaseDate } from "@/api/types";

function rd(over: Partial<ReleaseDate> = {}): ReleaseDate {
  return {
    country: "US",
    release_type: 3,
    type_label: "Theatrical (limited)",
    date: "2026-01-01T00:00:00Z",
    certification: "PG-13",
    ...over,
  };
}

describe("formatEventDate", () => {
  it("formats an ISO timestamp as 'Mon D, YYYY'", () => {
    expect(formatEventDate("2025-03-14T00:00:00Z")).toBe("Mar 14, 2025");
  });

  it("uses UTC so a late-UTC time does not roll the day", () => {
    expect(formatEventDate("2025-03-14T23:30:00Z")).toBe("Mar 14, 2025");
  });
});

describe("formatRelativeDate", () => {
  // A fixed `now`, so the distances are the test's rather than the clock's.
  const now = new Date("2026-09-23T12:00:00Z");
  const ago = (ms: number) => new Date(now.getTime() - ms).toISOString();

  const MINUTE = 60_000;
  const HOUR = 60 * MINUTE;
  const DAY = 24 * HOUR;

  it("counts minutes and hours inside the first day", () => {
    expect(formatRelativeDate(ago(5 * MINUTE), now)).toBe("5 minutes ago");
    expect(formatRelativeDate(ago(3 * HOUR), now)).toBe("3 hours ago");
  });

  it("says the near days as words rather than as a count of one", () => {
    // `numeric: "auto"` — "yesterday" is how a person says it, and "1 day ago" is not.
    expect(formatRelativeDate(ago(DAY), now)).toBe("yesterday");
    expect(formatRelativeDate(ago(3 * DAY), now)).toBe("3 days ago");
  });

  it("steps up to months and then years as the distance grows", () => {
    expect(formatRelativeDate(ago(45 * DAY), now)).toBe("2 months ago");
    expect(formatRelativeDate(ago(400 * DAY), now)).toBe("last year");
    expect(formatRelativeDate(ago(800 * DAY), now)).toBe("2 years ago");
  });

  it("is the coarsest unit that still says something, not the most precise", () => {
    // 30 days is a month rather than "30 days ago": this is a "when did something last
    // happen here" line, not a date, and the row shows a date where one is wanted.
    expect(formatRelativeDate(ago(30 * DAY), now)).toBe("last month");
    expect(formatRelativeDate(ago(29 * DAY), now)).toBe("29 days ago");
  });
});

describe("truncate", () => {
  it("leaves short text unchanged", () => {
    expect(truncate("short enough", 155)).toBe("short enough");
  });

  it("cuts long text on a word boundary and appends an ellipsis", () => {
    const long = `${"a".repeat(10)} ${"b".repeat(200)}`;
    const out = truncate(long, 20);
    expect(out.endsWith("…")).toBe(true);
    expect(out.length).toBeLessThanOrEqual(21);
  });

  it("does not truncate text at exactly max characters", () => {
    const exact = "a".repeat(155);
    expect(truncate(exact, 155)).toBe(exact);
  });

  it("hard-cuts at max when there is no word boundary in the window", () => {
    const noSpace = "a".repeat(200);
    const out = truncate(noSpace, 20);
    expect(out.endsWith("…")).toBe(true);
    expect(out.length).toBeLessThanOrEqual(21);
  });
});

describe("dayKey", () => {
  it("returns the UTC calendar date as YYYY-MM-DD", () => {
    expect(dayKey("2026-06-23T10:00:00Z")).toBe("2026-06-23");
  });

  it("uses UTC so a late-UTC time does not roll into the next day", () => {
    expect(dayKey("2026-06-23T23:59:00Z")).toBe("2026-06-23");
  });
});

describe("formatDayHeading", () => {
  it("formats a UTC day as a long weekday + date", () => {
    expect(formatDayHeading("2025-03-14T00:00:00Z")).toContain("March 14, 2025");
  });

  it("uses UTC so a late-UTC time keeps the same day", () => {
    expect(formatDayHeading("2025-03-14T23:30:00Z")).toContain("March 14, 2025");
  });
});

describe("formatUsd", () => {
  it("formats whole and 2-decimal amounts with a dollar sign", () => {
    expect(formatUsd(0)).toBe("$0.00");
    expect(formatUsd(1.5)).toBe("$1.50");
  });

  it("keeps sub-cent precision up to 4 fractional digits", () => {
    expect(formatUsd(0.0123)).toBe("$0.0123");
  });

  it("rounds to at most 4 fractional digits", () => {
    expect(formatUsd(0.012345)).toBe("$0.0123");
  });
});

describe("formatRuntime", () => {
  it("formats hours and minutes", () => {
    expect(formatRuntime(135)).toBe("2h 15m");
  });

  it("omits minutes when zero", () => {
    expect(formatRuntime(60)).toBe("1h");
  });

  it("omits hours when zero", () => {
    expect(formatRuntime(45)).toBe("45m");
  });

  it("returns empty string for zero", () => {
    expect(formatRuntime(0)).toBe("");
  });

  it("returns empty string for negative values", () => {
    expect(formatRuntime(-10)).toBe("");
  });
});

describe("formatLanguage", () => {
  it("resolves a known language code to its English display name", () => {
    expect(formatLanguage("en")).toBe("English");
  });

  it("falls back to uppercased code for unknown codes", () => {
    expect(formatLanguage("xx")).toBe("XX");
  });
});

describe("pickRating", () => {
  it("returns null when there are no release dates", () => {
    expect(pickRating([])).toBeNull();
  });

  it("returns null when no entry carries a certification", () => {
    expect(
      pickRating([rd({ certification: null }), rd({ country: "GB", certification: "" })]),
    ).toBeNull();
  });

  it("prefers the US rating", () => {
    expect(
      pickRating([
        rd({ country: "GB", certification: "15" }),
        rd({ country: "US", certification: "R" }),
      ]),
    ).toEqual({ certification: "R", country: "US" });
  });

  it("falls back to the first non-empty rating when no US entry", () => {
    expect(
      pickRating([
        rd({ country: "FR", certification: null }),
        rd({ country: "GB", certification: "15" }),
      ]),
    ).toEqual({ certification: "15", country: "GB" });
  });

  it("treats an empty-string certification as absent", () => {
    expect(
      pickRating([
        rd({ country: "US", certification: "" }),
        rd({ country: "GB", certification: "12A" }),
      ]),
    ).toEqual({ certification: "12A", country: "GB" });
  });
});

describe("formatCountryList", () => {
  it("returns null for an empty list", () => {
    expect(formatCountryList([])).toBeNull();
  });

  it("renders a single value alone", () => {
    expect(formatCountryList(["USA"])).toBe("USA");
  });

  it("joins with a slash, not a comma — the comma means 'next element'", () => {
    expect(formatCountryList(["Ireland", "UK", "USA"])).toBe("Ireland/UK/USA");
  });

  it("caps and reports the remainder", () => {
    const nine = [
      "Canada",
      "Colombia",
      "France",
      "Mexico",
      "Netherlands",
      "Switzerland",
      "Thailand",
      "UK",
      "USA",
    ];
    expect(formatCountryList(nine, { cap: 3 })).toBe("Canada/Colombia/France +6");
  });

  it("renders every value when uncapped", () => {
    const nine = [
      "Canada",
      "Colombia",
      "France",
      "Mexico",
      "Netherlands",
      "Switzerland",
      "Thailand",
      "UK",
      "USA",
    ];
    expect(formatCountryList(nine)).toBe(nine.join("/"));
  });

  it("does not append a remainder when the list exactly fills the cap", () => {
    expect(formatCountryList(["A", "B", "C"], { cap: 3 })).toBe("A/B/C");
  });
});

describe("filmParentheticalIfSent", () => {
  it("is the feed's parenthetical when the film's parts arrived", () => {
    expect(
      filmParentheticalIfSent({
        production_countries: ["USA"],
        directors: ["Christopher Nolan"],
        release_year: 2026,
        arc_stage: "shooting",
      }),
    ).toBe("USA, Dir: Christopher Nolan, 2026");
  });

  it("falls back to the arc-stage label, as the feed does, for a film with nothing else", () => {
    expect(
      filmParentheticalIfSent({
        production_countries: [],
        directors: [],
        release_year: null,
        arc_stage: "in_development",
      }),
    ).toBe("In development");
  });

  it("is null for a payload that carries none of the parts", () => {
    // An API older than the surface's parenthetical: there is no stage to fall back to, and
    // the caller writes the title alone.
    expect(filmParentheticalIfSent({})).toBeNull();
  });
});

describe("filmParenthetical", () => {
  const input = (over: Partial<Parameters<typeof filmParenthetical>[0]> = {}) => ({
    production_countries: [],
    directors: [],
    release_year: null,
    arc_stage: "in_development" as const,
    ...over,
  });

  it("renders all three elements in country, director, year order", () => {
    expect(
      filmParenthetical(
        input({
          production_countries: ["USA"],
          directors: ["Christopher Nolan"],
          release_year: 2010,
        }),
      ),
    ).toBe("USA, Dir: Christopher Nolan, 2010");
  });

  it("omits the year for the 78% of films that have none — no empty slot", () => {
    expect(
      filmParenthetical(
        input({ production_countries: ["Japan"], directors: ["Ryusuke Hamaguchi"] }),
      ),
    ).toBe("Japan, Dir: Ryusuke Hamaguchi");
  });

  it("renders the year alone", () => {
    expect(filmParenthetical(input({ release_year: 2010 }))).toBe("2010");
  });

  it("renders the country alone", () => {
    expect(filmParenthetical(input({ production_countries: ["South Korea"] }))).toBe("South Korea");
  });

  it("renders the director alone", () => {
    expect(filmParenthetical(input({ directors: ["Bong Joon-ho"] }))).toBe("Dir: Bong Joon-ho");
  });

  it("falls back to the arc-stage label only when all three are absent", () => {
    expect(filmParenthetical(input({ arc_stage: "shooting" }))).toBe("Shooting");
  });

  it("falls back to Canceled for a canceled film with nothing else to show", () => {
    expect(filmParenthetical(input({ arc_stage: "canceled" }))).toBe("Canceled");
  });

  it("joins co-directors with a slash", () => {
    expect(filmParenthetical(input({ directors: ["Ethan Coen", "Joel Coen"] }))).toBe(
      "Dir: Ethan Coen/Joel Coen",
    );
  });

  it("caps directors at two and reports the remainder", () => {
    const fourteen = Array.from({ length: 14 }, (_, i) => `Director ${i + 1}`);
    expect(filmParenthetical(input({ directors: fourteen }))).toBe(
      "Dir: Director 1/Director 2 +12",
    );
  });

  it("caps countries at three", () => {
    const nine = [
      "Canada",
      "Colombia",
      "France",
      "Mexico",
      "Netherlands",
      "Switzerland",
      "Thailand",
      "UK",
      "USA",
    ];
    expect(
      filmParenthetical(
        input({ production_countries: nine, directors: ["Apichatpong Weerasethakul"] }),
      ),
    ).toBe("Canada/Colombia/France +6, Dir: Apichatpong Weerasethakul");
  });
});

describe("formatHeadlineRelease", () => {
  const upcoming = {
    date: "2026-10-03",
    kind: "upcoming",
    country: "US",
    bucket: "limited",
  } satisfies HeadlineRelease;

  it("says a film has no date yet rather than blanking the line", () => {
    expect(formatHeadlineRelease(null)).toBe("No date yet");
  });

  it("opens an upcoming release with its bucket and country", () => {
    expect(formatHeadlineRelease(upcoming)).toBe("Opens Oct 3, 2026 · Limited · US");
  });

  it("puts a released date in the past tense, so it does not read as a date to wait for", () => {
    expect(
      formatHeadlineRelease({
        date: "2026-03-03",
        kind: "released",
        country: "US",
        bucket: "wide",
      }),
    ).toBe("Opened Mar 3, 2026 · Wide · US");
  });

  it("marks a primary date unconfirmed and claims no bucket or country for it", () => {
    expect(
      formatHeadlineRelease({ date: "2026-10-03", kind: "primary", country: null, bucket: null }),
    ).toBe("Oct 3, 2026 (unconfirmed)");
  });

  it("renders the date in UTC, so a YYYY-MM-DD never slips a day west of Greenwich", () => {
    expect(formatHeadlineRelease({ ...upcoming, date: "2026-01-01" })).toContain("Jan 1, 2026");
  });

  it("drops a missing bucket or country instead of leaving an empty separator", () => {
    expect(formatHeadlineRelease({ ...upcoming, bucket: null })).toBe("Opens Oct 3, 2026 · US");
    expect(formatHeadlineRelease({ ...upcoming, country: null })).toBe(
      "Opens Oct 3, 2026 · Limited",
    );
  });
});
