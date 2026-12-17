import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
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

describe("ShowAllButton with no total", () => {
  it("reads Show all with no number, for a list whose length is not known yet", () => {
    render(<ShowAllButton open={false} controls="rows" onToggle={() => {}} />);
    expect(screen.getByRole("button", { name: "Show all" })).toHaveAttribute(
      "aria-expanded",
      "false",
    );
  });
});
