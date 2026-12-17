import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { createRoutesStub } from "react-router";
import { FilmDetails } from "@/components/film/FilmDetails";
import type { FilmDetail } from "@/api/types";

const film: FilmDetail = {
  ref: "603-the-odyssey",
  title: "The Odyssey",
  release_date: "2026-07-17",
  release_year: 2026,
  poster_path: null,
  arc_stage: "shooting",
  day_groups: [],
  overview: null,
  tagline: null,
  runtime: 148,
  genres: ["Adventure", "Drama"],
  production_countries: [],
  vote_average: null,
  vote_count: null,
  original_language: "en",
  backdrop_path: null,
  production_companies: ["Universal Pictures"],
  collection: null,
  release_dates: [
    {
      country: "US",
      release_type: 3,
      type_label: "Theatrical (limited)",
      date: "2026-07-17T00:00:00Z",
      certification: "PG-13",
    },
  ],
  alternative_titles: [],
  cast: [],
  crew: [{ name: "Christopher Nolan", job: "Director", department: "Directing" }],
  tmdb_id: 603,
  imdb_id: "tt0133093",
};

/** Bare stub, no query client: a follow hook left on a row would throw for want of one, so the
 *  bare stub is also the assertion that the section carries no follow button (EF-16). */
function renderDetails(overrides: Partial<FilmDetail> = {}) {
  const Stub = createRoutesStub([
    { path: "/", Component: () => <FilmDetails film={{ ...film, ...overrides }} /> },
  ]);
  return render(<Stub initialEntries={["/"]} />);
}

describe("FilmDetails", () => {
  it("is one closed section named Details", async () => {
    const { container } = renderDetails();
    expect(await screen.findByRole("heading", { name: "Details" })).toBeInTheDocument();
    expect(container.querySelectorAll("details")).toHaveLength(1);
    expect(container.querySelector("details")).not.toHaveAttribute("open");
  });

  it("holds every row of D-4, and no director", async () => {
    renderDetails({
      production_countries: ["Ireland", "USA"],
      collection: { name: "The Odyssey Collection", id: 726871 },
      companies: [{ id: 33, name: "Universal Pictures" }, { name: "Syncopy" }],
    });
    await screen.findByRole("heading", { name: "Details" });
    const labels = Array.from(document.querySelectorAll("dt")).map((dt) => dt.textContent);
    expect(labels).toEqual([
      "Countries",
      "Collection",
      "Runtime",
      "Rating",
      "Genres",
      "Companies",
      "Links",
    ]);
    expect(screen.getByText("Ireland")).toBeInTheDocument();
    expect(screen.getByText("2h 28m")).toBeInTheDocument();
    expect(screen.getByText("PG-13")).toBeInTheDocument();
    expect(screen.getByText("Adventure")).toBeInTheDocument();
    expect(screen.getByText("Syncopy")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /imdb/i })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /tmdb/i })).toBeInTheDocument();
    // Beside the poster now (D-3), never here as well.
    expect(screen.queryByText("Christopher Nolan")).toBeNull();
    expect(screen.queryByText("Director")).toBeNull();
  });

  it("omits the rows a film has nothing for, keeping the links", async () => {
    renderDetails({
      runtime: null,
      genres: [],
      release_dates: [],
      production_companies: [],
      imdb_id: null,
    });
    await screen.findByRole("heading", { name: "Details" });
    const labels = Array.from(document.querySelectorAll("dt")).map((dt) => dt.textContent);
    expect(labels).toEqual(["Links"]);
    expect(screen.getByRole("link", { name: /tmdb/i })).toBeInTheDocument();
  });

  it("labels a single country and a single company in the singular", async () => {
    renderDetails({ production_countries: ["USA"] });
    expect(await screen.findByText("Country")).toBeInTheDocument();
    expect(screen.getByText("Company")).toBeInTheDocument();
  });

  it("shows the rating body's country when the rating is not US", async () => {
    renderDetails({
      release_dates: [{ ...film.release_dates[0], country: "GB", certification: "15" }],
    });
    expect(await screen.findByText("15")).toBeInTheDocument();
    expect(screen.getByText("GB")).toBeInTheDocument();
  });

  it("links the collection and each identified company, and nothing else to follow", async () => {
    renderDetails({
      collection: { name: "The Odyssey Collection", id: 726871 },
      companies: [{ id: 33, name: "Universal Pictures" }, { name: "Syncopy" }],
    });
    expect(await screen.findByRole("link", { name: "The Odyssey Collection" })).toHaveAttribute(
      "href",
      "/franchise/726871-the-odyssey-collection",
    );
    expect(screen.getByRole("link", { name: "Universal Pictures" })).toHaveAttribute(
      "href",
      "/studio/33-universal-pictures",
    );
    // A link here would point at `/studio/undefined`.
    expect(screen.queryByRole("link", { name: "Syncopy" })).toBeNull();
    expect(screen.queryAllByRole("button")).toHaveLength(0);
  });

  it("names a collection with no id without linking it", async () => {
    renderDetails({ collection: { name: "The Odyssey Collection" } });
    expect(await screen.findByText("The Odyssey Collection")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "The Odyssey Collection" })).toBeNull();
  });
});
