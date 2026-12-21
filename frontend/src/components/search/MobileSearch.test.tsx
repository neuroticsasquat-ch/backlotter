import { describe, expect, it } from "vitest";
import { act, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Outlet, createRoutesStub } from "react-router";
import { server } from "@/test/msw/server";
import { headerSearchHandlers } from "@/test/msw/search";
import { MobileSearch } from "@/components/search/MobileSearch";
import type { FilmIndexItem, PersonSearchItem } from "@/api/types";

const film: FilmIndexItem = {
  ref: "the-odyssey-2026",
  title: "The Odyssey",
  release_year: 2026,
  poster_path: null,
  arc_stage: "wrapped",
};

const person: PersonSearchItem = {
  id: 525,
  name: "Christopher Nolan",
  known_for_department: "Directing",
  profile_path: null,
};

/** The search in a persistent layout, with a page per destination so a choice can be asserted by
 *  where it lands. `jsdom` has no `showModal`; `test/setup.ts` stands in for it. */
function renderSearch(path = "/") {
  server.use(...headerSearchHandlers({ films: [film], people: [person] }));
  const Stub = createRoutesStub([
    {
      path: "/",
      Component: () => (
        <>
          <MobileSearch className="" />
          <Outlet />
        </>
      ),
      children: [
        { index: true, Component: () => <p>home-page</p> },
        { path: "film/:ref", Component: () => <p>film-page</p> },
        { path: "person/:ref", Component: () => <p>person-page</p> },
      ],
    },
  ]);
  render(<Stub initialEntries={[path]} />);
  return userEvent.setup();
}

const searchButton = () => screen.getByRole("button", { name: /^search$/i });
const dialog = () => screen.getByRole("dialog", { hidden: true }) as HTMLDialogElement;
const field = () => screen.getByRole("combobox");

async function openAndType(user: ReturnType<typeof userEvent.setup>, query = "od") {
  await user.click(searchButton());
  await user.type(field(), query);
  await screen.findByRole("option", { name: /The Odyssey/i });
}

describe("MobileSearch (NEU-3079, D-3)", () => {
  it("is closed until the button is tapped", () => {
    renderSearch();
    expect(dialog().open).toBe(false);
    expect(screen.queryByRole("combobox")).toBeNull();
  });

  it("opens over the page with the field focused and empty", async () => {
    const user = renderSearch();
    await user.click(searchButton());
    expect(dialog().open).toBe(true);
    expect(screen.getByRole("dialog", { name: /^search$/i })).toBeInTheDocument();
    expect(field()).toHaveFocus();
    expect(field()).toHaveValue("");
  });

  it("shows the results in their groups", async () => {
    const user = renderSearch();
    await openAndType(user);
    expect(screen.getAllByRole("group").map((g) => g.textContent)).toEqual([
      expect.stringMatching(/^Films/),
      expect.stringMatching(/^People/),
    ]);
  });

  it("closes on Cancel, hands focus back to the button, and opens empty next time", async () => {
    const user = renderSearch();
    await openAndType(user);
    await user.click(screen.getByRole("button", { name: /^cancel$/i }));
    expect(dialog().open).toBe(false);
    expect(searchButton()).toHaveFocus();

    await user.click(searchButton());
    expect(field()).toHaveValue("");
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it("closes on Escape", async () => {
    const user = renderSearch();
    await openAndType(user);
    await user.keyboard("{Escape}");
    expect(dialog().open).toBe(false);
    expect(searchButton()).toHaveFocus();
  });

  it("closes when a result is chosen, and goes there", async () => {
    const user = renderSearch();
    await openAndType(user);
    await user.click(screen.getByRole("link", { name: /The Odyssey/i }));
    expect(await screen.findByText("film-page")).toBeInTheDocument();
    expect(dialog().open).toBe(false);
    // Focus is the new page's, not handed back to the bar.
    expect(searchButton()).not.toHaveFocus();
  });

  it("closes when the result chosen is the page already open", async () => {
    const user = renderSearch(`/film/${film.ref}`);
    await openAndType(user);
    await user.click(screen.getByRole("link", { name: /The Odyssey/i }));
    expect(dialog().open).toBe(false);
    expect(screen.getByText("film-page")).toBeInTheDocument();
  });

  it("opens the first result on Enter", async () => {
    const user = renderSearch();
    await openAndType(user);
    await user.keyboard("{Enter}");
    expect(await screen.findByText("film-page")).toBeInTheDocument();
    expect(dialog().open).toBe(false);
  });

  it("opens the highlighted result on Enter", async () => {
    const user = renderSearch();
    await openAndType(user);
    await user.keyboard("{ArrowDown}{ArrowDown}{Enter}");
    expect(await screen.findByText("person-page")).toBeInTheDocument();
  });

  it("keeps the query and the results when the field loses focus", async () => {
    // iOS blurs the field when the keyboard is hidden; the reader is still reading the results.
    const user = renderSearch();
    await openAndType(user);
    act(() => field().blur());
    expect(field()).not.toHaveFocus();
    expect(field()).toHaveValue("od");
    expect(screen.getByRole("option", { name: /The Odyssey/i })).toBeInTheDocument();
    expect(dialog().open).toBe(true);
  });
});
