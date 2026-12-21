import { createRoutesStub } from "react-router";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { FilmRow } from "@/api/types";
import { EntityFilmRow, EntityFilmSection } from "@/components/entity/EntityFilmRow";

/** A row as today's API sends it: the film, its headline release and its title parenthetical
 *  parts (NEU-3050). */
const filmRow = (overrides: Partial<FilmRow> = {}): FilmRow => ({
  id: "11111111-1111-4111-8111-111111111111",
  tmdb_id: 603,
  ref: "603-the-odyssey",
  slug: "the-odyssey",
  title: "The Odyssey",
  poster_path: "/poster.jpg",
  headline_release: { date: "2026-07-17", kind: "upcoming", country: "US", bucket: "wide" },
  production_countries: ["UK", "USA"],
  directors: ["Christopher Nolan"],
  release_year: 2026,
  arc_stage: "shooting",
  ...overrides,
});

function renderRow(film: FilmRow) {
  const Stub = createRoutesStub([
    {
      path: "/e",
      Component: () => (
        <ul>
          <EntityFilmRow film={film} />
        </ul>
      ),
    },
  ]);
  render(<Stub initialEntries={["/e"]} />);
}

describe("EntityFilmRow", () => {
  it("writes the title with the feed's title parenthetical, as one link to the film", () => {
    // NEU-3050: the Upcoming and Recently released rows name the films the feed names, so they
    // name them the same way.
    renderRow(filmRow());

    expect(
      screen.getByRole("link", { name: "The Odyssey (UK/USA, Dir: Christopher Nolan, 2026)" }),
    ).toHaveAttribute("href", "/film/603-the-odyssey");
  });

  it("is one link, which stretches over the row, and its poster is not a link (NEU-3088 D-5)", () => {
    renderRow(filmRow());

    // Counted in the DOM, not by role: a link hidden from assistive tech would still be a tap
    // target of its own.
    const links = document.querySelectorAll("a");
    expect(links).toHaveLength(1);
    expect(links[0].className).toContain("after:inset-0");
    expect(document.querySelector("img")?.closest("a")).toBeNull();
    expect(screen.getByRole("listitem").className).toContain("relative");
  });

  it("falls back to the arc stage for a film with no country, director or year", () => {
    renderRow(
      filmRow({
        title: "Untitled",
        production_countries: [],
        directors: [],
        release_year: null,
        arc_stage: "in_development",
      }),
    );

    expect(screen.getByRole("link", { name: "Untitled (In development)" })).toBeInTheDocument();
  });

  it("writes the title alone for a row that carries no parenthetical parts", () => {
    // The API deploys before the Worker and nothing validates the payload, so a row from an
    // API older than NEU-3050 has none of the four fields.
    renderRow(
      filmRow({
        production_countries: undefined,
        directors: undefined,
        release_year: undefined,
        arc_stage: undefined,
      }),
    );

    expect(screen.getByRole("link", { name: "The Odyssey" })).toBeInTheDocument();
  });

  it("still cites the headline release under the title", () => {
    renderRow(filmRow());

    expect(screen.getByText("Opens Jul 17, 2026 · Wide · US")).toBeInTheDocument();
  });

  it("gives a film with no date its stage where the date would be (NEU-3070 D-2)", () => {
    renderRow(filmRow({ headline_release: null, arc_stage: "wrapped" }));
    expect(screen.getByText("Wrapped")).toBeInTheDocument();
    expect(screen.queryByText("No date yet")).not.toBeInTheDocument();
  });

  it("reads Released for an undated film that has come out", () => {
    renderRow(filmRow({ headline_release: null, arc_stage: "released" }));
    expect(screen.getByText("Released")).toBeInTheDocument();
  });

  it("says No date yet for an undated row from an API that sent no stage", () => {
    renderRow(filmRow({ headline_release: null, arc_stage: undefined }));
    expect(screen.getByText("No date yet")).toBeInTheDocument();
  });
});

/** `n` rows, "Film 1" to "Film n". */
const rows = (n: number) =>
  Array.from({ length: n }, (_, i) =>
    filmRow({ id: `f${i}`, ref: `${i}-film`, title: `Film ${i + 1}` }),
  );

function renderSection(films: FilmRow[], limit?: number) {
  const Stub = createRoutesStub([
    {
      path: "/e",
      Component: () => (
        <>
          <p>Rendered</p>
          <EntityFilmSection
            heading="Upcoming"
            items={films}
            limit={limit}
            renderRow={(film, hidden) => (
              <EntityFilmRow key={film.id} film={film} hidden={hidden} />
            )}
          />
        </>
      ),
    },
  ]);
  return render(<Stub initialEntries={["/e"]} />);
}

describe("EntityFilmSection", () => {
  it.each([
    [7, 5, 7],
    [8, 5, 5],
    [5, 3, 5],
    [6, 3, 3],
  ])("shows %i rows at a limit of %i as %i", async (total, limit, shown) => {
    renderSection(rows(total), limit);
    expect(await screen.findAllByRole("listitem")).toHaveLength(shown);
    // Folded rows stay in the HTML, hidden.
    expect(document.querySelectorAll("li")).toHaveLength(total);
    if (shown === total) expect(screen.queryByRole("button")).toBeNull();
    else expect(screen.getByRole("button", { name: `Show all ${total}` })).toBeInTheDocument();
  });

  it("opens in place by keyboard and reports it", async () => {
    renderSection(rows(8));
    const button = await screen.findByRole("button", { name: "Show all 8" });
    button.focus();
    await userEvent.keyboard("{Enter}");
    expect(screen.getAllByRole("listitem")).toHaveLength(8);
    expect(screen.getByRole("button", { name: "Show fewer" })).toHaveAttribute(
      "aria-expanded",
      "true",
    );
  });

  it("counts its films in its heading", async () => {
    renderSection(rows(2));
    expect(await screen.findByRole("heading", { name: "Upcoming (2)" })).toBeInTheDocument();
  });

  it("renders nothing with no films", async () => {
    const { container } = renderSection([]);
    await screen.findByText("Rendered");
    expect(container.querySelector("section")).toBeNull();
  });
});
