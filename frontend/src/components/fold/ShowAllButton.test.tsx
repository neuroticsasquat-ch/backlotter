import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ShowAllButton } from "@/components/fold/ShowAllButton";
import { useFold } from "@/components/fold/use-fold";

/** A list wired the way every folded list on the site is: rows marked `hidden`, never left out. */
function Harness({ total, limit }: { total: number; limit?: number }) {
  const fold = useFold(total, limit);
  return (
    <>
      <ul id={fold.listId}>
        {Array.from({ length: total }, (_, i) => (
          <li key={i} hidden={fold.isFolded(i)}>
            Row {i + 1}
          </li>
        ))}
      </ul>
      {fold.folds && (
        <ShowAllButton
          total={total}
          open={fold.open}
          controls={fold.listId}
          onToggle={fold.toggle}
        />
      )}
    </>
  );
}

function visibleRows() {
  return screen.getAllByRole("listitem").filter((li) => !li.hidden).length;
}

describe("the fold", () => {
  it.each([5, 7])("shows all %i rows with no button", (total) => {
    render(<Harness total={total} />);
    expect(visibleRows()).toBe(total);
    expect(screen.queryByRole("button")).toBeNull();
  });

  it.each([8, 9])("folds %i rows to five, keeping the rest in the page", (total) => {
    render(<Harness total={total} />);
    expect(visibleRows()).toBe(5);
    // Hidden, not removed: the folded rows are still in the document.
    expect(screen.getAllByRole("listitem", { hidden: true })).toHaveLength(total);
    expect(screen.getByRole("button", { name: `Show all ${total}` })).toBeInTheDocument();
  });

  it("takes a limit of three", () => {
    render(<Harness total={6} limit={3} />);
    expect(visibleRows()).toBe(3);
    expect(screen.getByRole("button", { name: "Show all 6" })).toBeInTheDocument();
  });

  it("opens in place, says so, and closes again", async () => {
    render(<Harness total={9} />);
    const button = screen.getByRole("button", { name: "Show all 9" });
    expect(button).toHaveAttribute("aria-expanded", "false");
    expect(button).toHaveAttribute("aria-controls", screen.getByRole("list").id);

    await userEvent.click(button);
    expect(visibleRows()).toBe(9);
    expect(button).toHaveAttribute("aria-expanded", "true");
    expect(button).toHaveTextContent("Show fewer");

    await userEvent.click(button);
    expect(visibleRows()).toBe(5);
    expect(button).toHaveTextContent("Show all 9");
  });

  it("works by keyboard", async () => {
    render(<Harness total={8} />);
    await userEvent.tab();
    expect(screen.getByRole("button")).toHaveFocus();
    await userEvent.keyboard("{Enter}");
    expect(visibleRows()).toBe(8);
    await userEvent.keyboard(" ");
    expect(visibleRows()).toBe(5);
  });
});

describe("Show fewer (NEU-3084 D-7)", () => {
  afterEach(() => vi.restoreAllMocks());

  /** Puts every element's box at `top`, as the page would after rows above it are removed. */
  function placeAt(top: number) {
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({
      top,
      bottom: top + 20,
    } as DOMRect);
  }

  it("scrolls the button back into view and focuses it once it closes the list", async () => {
    render(<Harness total={9} />);
    const button = screen.getByRole("button");
    await userEvent.click(button);
    const scroll = vi.spyOn(HTMLElement.prototype, "scrollIntoView");
    placeAt(-2000);
    // A tap in Safari does not focus a button, so close it with a click that leaves focus alone.
    button.blur();

    fireEvent.click(button);
    expect(scroll).toHaveBeenCalledOnce();
    expect(scroll.mock.contexts[0]).toBe(button);
    expect(button).toHaveFocus();
  });

  it("does not scroll when the button is still in view", async () => {
    render(<Harness total={9} />);
    const button = screen.getByRole("button");
    await userEvent.click(button);
    const scroll = vi.spyOn(HTMLElement.prototype, "scrollIntoView");
    placeAt(100);

    await userEvent.click(button);
    expect(scroll).not.toHaveBeenCalled();
    expect(button).toHaveFocus();
  });

  it("does not scroll when it opens the list", async () => {
    const scroll = vi.spyOn(HTMLElement.prototype, "scrollIntoView");
    placeAt(-2000);
    render(<Harness total={9} />);
    await userEvent.click(screen.getByRole("button"));
    expect(scroll).not.toHaveBeenCalled();
  });
});

describe("ShowAllButton's list name (NEU-3084 D-8)", () => {
  it("reads the list's name after the visible words, without showing it", () => {
    render(
      <ShowAllButton
        total={32}
        open={false}
        controls="rows"
        onToggle={() => {}}
        listName="Film updates, Wednesday, December 16, 2026"
      />,
    );
    const button = screen.getByRole("button", {
      name: "Show all 32, Film updates, Wednesday, December 16, 2026",
    });
    expect(within(button).getByText(/Film updates/)).toHaveClass("sr-only");
  });
});

describe("ShowAllButton with no total", () => {
  it("reads Show all with no number, for a list whose length is not known yet", () => {
    render(<ShowAllButton open={false} controls="rows" onToggle={() => {}} />);
    expect(screen.getByRole("button", { name: "Show all" })).toHaveAttribute(
      "aria-expanded",
      "false",
    );
  });
});
