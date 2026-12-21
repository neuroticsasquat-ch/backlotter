import { createRoutesStub } from "react-router";
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { renderToString } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { dayItem } from "@/test/feed-fixtures";
import type { FeedDayItem, FilmEvent } from "@/api/types";
import { FeedDayGroups } from "@/components/feed/FeedDayGroups";
import { SMALLER_ROLES_LINK, SMALLER_ROLES_REST } from "@/components/feed/SmallerRolesLine";
import { AuthProviders } from "@/test/auth-providers";

/** All updates' day body on its own, inside a router for its links and the account its
 *  smaller-roles line asks about (NEU-3087). */
function stub(items: FeedDayItem[]) {
  return createRoutesStub([
    {
      path: "/",
      Component: () => (
        <AuthProviders>
          <FeedDayGroups items={items} />
        </AuthProviders>
      ),
    },
  ]);
}

function renderDays(items: FeedDayItem[]) {
  const Stub = stub(items);
  return render(<Stub initialEntries={["/"]} />);
}

function evt(event_id: string, event_type: string, summary: string): FilmEvent {
  return {
    event_id,
    event_type,
    confidence: "confirmed",
    created_at: "2026-06-23T10:00:00Z",
    occurred_at: "2026-06-23T10:00:00Z",
    summary,
    summary_edited: false,
    status: "published",
    superseded_by: null,
    video_key: null,
    provenance: "catalog",
    sources: [],
  };
}

/** `n` films, each with one update of `type`, in the order the API sent them. */
function films(n: number, type: string, overrides: Partial<FeedDayItem> = {}): FeedDayItem[] {
  return Array.from({ length: n }, (_, i) =>
    dayItem(`${type}-${i}`, {
      film_title: `${type} ${i}`,
      events: [evt(`${type}-${i}-e`, type, `${type} ${i} changed.`)],
      event_types: [type],
      ...overrides,
    }),
  );
}

/** The film rows under one group's heading, hidden or not: the heading, its note when it has
 *  one, then the element holding the rows. */
function rowsUnder(label: string) {
  const heading = screen.getByRole("heading", { level: 3, name: label });
  const list = heading.parentElement!.querySelector(":scope > div")!;
  return [...list.children] as HTMLElement[];
}

function visible(rows: HTMLElement[]) {
  return rows.filter((row) => !row.hidden);
}

const DAY = "Tuesday, June 23, 2026";

describe("the fold on All updates (NEU-3084)", () => {
  it.each([5, 7])("shows a group of %i films whole, with no button", (n) => {
    renderDays(films(n, "release_date"));
    expect(visible(rowsUnder("Film updates"))).toHaveLength(n);
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("folds a group of 8 films to five, with Show all 8", () => {
    renderDays(films(8, "release_date"));
    expect(visible(rowsUnder("Film updates"))).toHaveLength(5);
    expect(
      screen.getByRole("button", { name: `Show all 8, Film updates, ${DAY}` }),
    ).toHaveAttribute("aria-expanded", "false");
  });

  it("never folds In the news", () => {
    renderDays(films(13, "trailer", { news_backed: true }));
    expect(visible(rowsUnder("In the news"))).toHaveLength(13);
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("opens only its own group, by click, and reads Show fewer once open", async () => {
    renderDays([...films(8, "release_date"), ...films(9, "casting")]);
    const button = screen.getByRole("button", { name: /^Show all 8,/ });
    expect(button).toHaveAttribute("aria-controls", rowsUnder("Film updates")[0].parentElement!.id);

    await userEvent.click(button);
    expect(visible(rowsUnder("Film updates"))).toHaveLength(8);
    expect(visible(rowsUnder("Cast and crew changes"))).toHaveLength(5);
    expect(button).toHaveAttribute("aria-expanded", "true");
    expect(button).toHaveAccessibleName(`Show fewer, Film updates, ${DAY}`);

    await userEvent.click(button);
    expect(visible(rowsUnder("Film updates"))).toHaveLength(5);
  });

  it("opens its own group only by keyboard, reached by Tab past the rows shown", async () => {
    renderDays([...films(8, "release_date"), ...films(9, "casting")]);
    const button = screen.getByRole("button", { name: /^Show all 8,/ });
    // Tab skips the hidden rows' links, so the button is reached past the five shown.
    for (let i = 0; i < 50 && document.activeElement !== button; i++) await userEvent.tab();
    expect(button).toHaveFocus();

    await userEvent.keyboard("{Enter}");
    expect(visible(rowsUnder("Film updates"))).toHaveLength(8);
    expect(visible(rowsUnder("Cast and crew changes"))).toHaveLength(5);
    await userEvent.keyboard(" ");
    expect(visible(rowsUnder("Film updates"))).toHaveLength(5);
  });

  it("keeps the poster strip to films shown while folded, opened or not (D-6)", async () => {
    const withPosters = [...films(8, "release_date"), ...films(1, "casting")].map((item) => ({
      ...item,
      poster_path: `/${item.film_ref}.jpg`,
    }));
    renderDays(withPosters);
    const strip = () => screen.getAllByRole("img").map((img) => img.getAttribute("alt"));
    const before = strip();
    expect(before).toEqual([
      ...[0, 1, 2, 3, 4].map((i) => `release_date ${i} poster`),
      "casting 0 poster",
    ]);

    await userEvent.click(screen.getByRole("button", { name: /^Show all 8,/ }));
    expect(strip()).toEqual(before);
  });

  it("shows the first five the API sent, and renders the rest on the server, hidden", () => {
    const items = films(8, "release_date");
    const Stub = stub(items);
    const container = document.createElement("div");
    container.innerHTML = renderToString(<Stub initialEntries={["/"]} />);

    const heading = within(container).getByRole("heading", { level: 3, name: "Film updates" });
    const rows = [...heading.parentElement!.querySelector(":scope > div")!.children];
    expect(rows.map((row) => row.querySelector("a")?.getAttribute("href"))).toEqual(
      items.map((item) => `/film/${item.film_ref}`),
    );
    expect(rows.map((row) => row.hasAttribute("hidden"))).toEqual([
      false,
      false,
      false,
      false,
      false,
      true,
      true,
      true,
    ]);
  });

  it("keeps a film's two changes in one group on its one row, folded or not", async () => {
    const heat = dayItem("heat-2", {
      film_title: "Heat 2",
      events: [
        evt("heat-date", "release_date", "US Wide release date slipped."),
        evt("heat-wrap", "production_wrap", "Filming has wrapped."),
      ],
      event_types: ["release_date", "production_wrap"],
    });
    // Seventh in Film updates: behind the fold until it opens.
    renderDays([...films(6, "trailer"), heat, ...films(1, "canceled")]);

    const row = rowsUnder("Film updates")[6];
    expect(row).not.toBeVisible();
    expect(within(row).getAllByRole("link", { name: /Heat 2/, hidden: true })).toHaveLength(1);
    expect(row).toHaveTextContent("US Wide release date slipped.");
    expect(row).toHaveTextContent("Filming has wrapped.");

    await userEvent.click(screen.getByRole("button", { name: /^Show all 8,/ }));
    expect(row).toBeVisible();
  });

  it("names each button's group and day, so two days' buttons differ by more than a number", () => {
    renderDays([...films(8, "release_date"), ...films(8, "release_date", { day: "2026-06-22" })]);
    expect(screen.getAllByRole("button").map((button) => button.textContent)).toEqual([
      `Show all 8, Film updates, ${DAY}`,
      "Show all 8, Film updates, Monday, June 22, 2026",
    ]);
  });
});

describe("film rows (NEU-3088 D-4)", () => {
  it("makes each row of a folding group one link to its film, stretched over the row", () => {
    renderDays(films(2, "release_date"));

    for (const row of rowsUnder("Film updates")) {
      const links = row.querySelectorAll("a");
      expect(links).toHaveLength(1);
      expect(links[0].className).toContain("after:inset-0");
      expect(row.className).toContain("relative");
    }
  });
});

describe("the smaller-roles line (NEU-3087, UX-21)", () => {
  const line = () => screen.queryAllByRole("link", { name: SMALLER_ROLES_LINK });

  function sectionOf(day: string) {
    return screen.getByText(day).closest("section")!;
  }

  it("shows once, under the Cast and crew changes group of the newest day that has one", () => {
    renderDays([
      ...films(1, "release_date", { day: "2026-06-25" }),
      ...films(2, "casting", { day: "2026-06-24" }),
      ...films(2, "casting", { day: "2026-06-23" }),
    ]);
    expect(line()).toHaveLength(1);
    const group = within(sectionOf("Wednesday, June 24, 2026")).getByRole("heading", {
      level: 3,
      name: "Cast and crew changes",
    }).parentElement!;
    expect(within(group).getByRole("link", { name: SMALLER_ROLES_LINK })).toBeInTheDocument();
    expect(group).toHaveTextContent(SMALLER_ROLES_LINK + SMALLER_ROLES_REST);
  });

  it("sits below the group's fold button", () => {
    renderDays(films(8, "casting"));
    const button = screen.getByRole("button", { name: /^Show all 8/ });
    const [link] = line();
    expect(button.compareDocumentPosition(link)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  });

  it("does not show when no day has the group", () => {
    renderDays([
      ...films(2, "release_date", { day: "2026-06-24" }),
      ...films(2, "trailer", { day: "2026-06-23", news_backed: true }),
    ]);
    expect(line()).toHaveLength(0);
  });
});
