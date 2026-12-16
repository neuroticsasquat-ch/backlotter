import { createRoutesStub } from "react-router";
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { FilmRow } from "@/api/types";
import { EntityFilmRow } from "@/components/entity/EntityFilmRow";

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
    // name them the same way. The poster's link is hidden from assistive tech, which leaves
    // this the row's one link.
    renderRow(filmRow());

    expect(
      screen.getByRole("link", { name: "The Odyssey (UK/USA, Dir: Christopher Nolan, 2026)" }),
    ).toHaveAttribute("href", "/film/603-the-odyssey");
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
});
