import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { renderToString } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { FilmPlot } from "@/components/film/FilmPlot";

const LONG_PLOT =
  "A contemporary retelling of Homer's epic voyage, following a veteran's ten-year journey " +
  "home across a sea of monsters, gods and temptations, while at home suitors crowd his hall.";

/** jsdom has no layout, so every height is 0 and nothing ever overflows. Stub the two heights
 *  the component compares to make the clamped text hide some of itself. */
function stubOverflow() {
  vi.spyOn(HTMLElement.prototype, "scrollHeight", "get").mockReturnValue(120);
  vi.spyOn(HTMLElement.prototype, "clientHeight", "get").mockReturnValue(60);
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("FilmPlot", () => {
  it("shows the Plot heading and the overview open, cut to three lines", () => {
    render(<FilmPlot overview="A gripping story unfolds." />);
    expect(screen.getByRole("heading", { name: "Plot" })).toBeInTheDocument();
    const text = screen.getByText("A gripping story unfolds.");
    expect(text).toBeVisible();
    expect(text).toHaveClass("line-clamp-3");
    expect(screen.queryByRole("group")).not.toBeInTheDocument();
  });

  it("shows no button when the text fits", () => {
    render(<FilmPlot overview="A gripping story unfolds." />);
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("shows More when the text overflows, and reveals the rest by keyboard", async () => {
    stubOverflow();
    const user = userEvent.setup();
    render(<FilmPlot overview={LONG_PLOT} />);

    const button = await screen.findByRole("button", { name: "More" });
    expect(button).toHaveAttribute("aria-expanded", "false");
    expect(button).toHaveAttribute("aria-controls", screen.getByText(LONG_PLOT).id);

    await user.tab();
    expect(button).toHaveFocus();
    await user.keyboard("{Enter}");

    expect(button).toHaveAttribute("aria-expanded", "true");
    expect(button).toHaveTextContent("Less");
    expect(screen.getByText(LONG_PLOT)).not.toHaveClass("line-clamp-3");

    await user.keyboard(" ");
    expect(button).toHaveAttribute("aria-expanded", "false");
    expect(button).toHaveTextContent("More");
    expect(screen.getByText(LONG_PLOT)).toHaveClass("line-clamp-3");
  });

  it("renders nothing when overview is null", () => {
    const { container } = render(<FilmPlot overview={null} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("renders nothing when overview is an empty string", () => {
    const { container } = render(<FilmPlot overview="" />);
    expect(container).toBeEmptyDOMElement();
  });

  it("puts the whole plot in the server-rendered HTML, with no button", () => {
    const html = renderToString(<FilmPlot overview={LONG_PLOT} />);
    // React escapes the apostrophe; compare against the text as the HTML parser reads it back.
    const doc = new DOMParser().parseFromString(html, "text/html");
    const text = doc.querySelector("p");
    expect(text?.textContent).toBe(LONG_PLOT);
    // A parsed document has no window, which jest-dom's matchers need, so read the class list.
    expect(text?.classList.contains("line-clamp-3")).toBe(true);
    expect(doc.querySelector("button")).toBeNull();
  });
});
